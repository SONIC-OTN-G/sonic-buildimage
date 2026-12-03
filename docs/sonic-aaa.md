# SONiC AAA 机制说明

## 1. sonic 支持的账号认证（4 种）

SONiC 的认证底座是 Linux 的 PAM + NSS：PAM 负责「验证密码」，NSS 负责「把账号解析成本地用户并映射权限」。四类认证的差异只在于把哪一层替换成远端服务。

出厂默认 `AAA|authentication|login = local`（`src/sonic-yang-models/yang-models/sonic-system-aaa.yang:47`、`src/sonic-host-services/scripts/hostcfgd:357`），远端认证是配置后才生效。

### 1.1 TACACS+（TACPLUS）

| 项 | 内容 |
|---|---|
| 协议／端口 | TCP/49 |
| 凭证保护 | 共享密钥（passkey）加密整个报文 body |
| 认证模块 | `pam_tacplus.so`（`data/templates/common-auth-sonic.j2:25-29`） |
| 用户来源 | 服务器授权响应回传 priv level，`libnss-tacplus` 映射成本地影子账号 |
| 权限映射 | priv → `user_priv` 配置 → `remote_user`（gid 999）／`remote_user_su`（gid 1000，`admin,sudo,docker`） |
| 命令授权 | **支持逐命令授权**（`bash_tacplus`） |
| CONFIG_DB 表 | `TACPLUS`、`TACPLUS_SERVER` |

关键点：`libnss-tacplus` 的 `getpwnam` 会主动向 TACACS+ 服务器发 **authorization** 请求取用户特权等级（`src/tacacs/nss/libnss-tacplus/nss_tacplus.c:866`、`:891`），这发生在 PAM 验证密码之前。

> 约束：启用 `tacacs+` 认证时必须有全局 passkey，否则 YANG `must` 与 CLI 都会拒绝（`sonic-system-aaa.yang:50`、`src/sonic-utilities/config/main.py:2790`）。

### 1.2 RADIUS

| 项 | 内容 |
|---|---|
| 协议／端口 | UDP/1812（认证）、UDP/1813（计费） |
| 凭证保护 | 只加密 `User-Password` 字段，`User-Name` 等属性明文 |
| 认证模块 | `pam_radius_auth.so`（`common-auth-sonic.j2:31-69`） |
| 用户来源 | 服务器回传 `Management-Privilege-Level`（`src/radius/nss/libnss-radius/nss_radius_common.h:37`） |
| 权限映射 | MPL → `libnss-radius` 本地账号与群组（`nss_radius_common.c:150`、`:164`） |
| 命令授权 | **不支持**逐命令授权 |
| CONFIG_DB 表 | `RADIUS`、`RADIUS_SERVER` |

关键点：每台服务器单独生成 `/etc/pam_radius_auth.d/<ip>_<port>.conf`，权限 `0600`（`hostcfgd:829-835`）；最多 8 台（`src/sonic-utilities/config/aaa.py:11`）。

### 1.3 LDAP

| 项 | 内容 |
|---|---|
| 协议／端口 | 389（明文）、636（LDAPS）、或 StartTLS |
| 凭证保护 | simple bind 密码在明文 389 上可见；LDAPS／StartTLS 才加密 |
| 认证模块 | `pam_ldap.so`（`common-auth-sonic.j2:71-79`） |
| 用户来源 | nslcd 查询 LDAP 目录树（DIT）中的条目 |
| 权限映射 | 目录条目自带的 uid/gid／群组；登录时 `pam_mkhomedir` 建家目录 |
| 命令授权 | **不支持**逐命令授权 |
| CONFIG_DB 表 | `LDAP`、`LDAP_SERVER` |

关键点：LDAP 认证是 **bind 操作验密码**，不是「树上找得到条目」就算通过。只有 `bind_dn`／`base_dn`／`bind_password`／服务器齐全且 login 含 `ldap`，才启用 `nslcd`（`hostcfgd:437`、`:241`）。

### 1.4 原生 Linux

| 项 | 内容 |
|---|---|
| 认证模块 | `pam_unix.so`（`common-auth-sonic.j2:12-13`、`:80-82`） |
| 账号存储 | `/etc/passwd` + `/etc/shadow` |
| 默认管理员 | `admin`，gid 固定 1000，群组 `sudo,docker`（`build_debian.sh:294`、`:920`） |
| 密码标准 | `PASSW_HARDENING\|POLICIES` → `pam_pwquality`／`pam_pwhistory`（`common-password.j2:27-35`） |
| 命令授权 | 无远端逐命令授权，靠 Linux 文件权限 + `sudo` 群组 |
| 角色 | 远端方法失败时的本机兜底 |

### 1.5 总览表

| 认证方式 | 协议／端口 | 本地/远端 | 凭证加密范围 | 用户来源 | 本地映射 | 逐命令授权 | CONFIG_DB |
|---|---|---|---|---|---|---|---|
| TACACS+ | TCP/49 | 远端 | 整包 body | 服务器 authorization 响应 | priv → remote_user(_su) | 支持（bash_tacplus） | `TACPLUS`、`TACPLUS_SERVER` |
| RADIUS | UDP/1812、1813 | 远端 | 仅 User-Password | 服务器 MPL | MPL → 本地账号/群组 | 不支持 | `RADIUS`、`RADIUS_SERVER` |
| LDAP | TCP/389、636 | 远端 | 389 明文 / 636 加密 | 目录树条目 | 条目 uid/gid | 不支持 | `LDAP`、`LDAP_SERVER` |
| 原生 Linux | 本机 | 本地 | `/etc/shadow` 哈希 | `/etc/passwd` | 即本机账号 | 文件权限 + sudo | — |

---

## 2. 认证流程（mermaid sequence diagram）

PAM 与 NSS 的分工先讲清：

- **NSS**：`getpwnam` 解析用户。远端方案在这里决定「这个账号映射成本地哪个人、属于哪些群组」。
- **PAM**：应用（sshd／login）调用，按 `/etc/pam.d/common-auth-sonic` 的栈验证密码。
- 顺序：sshd 先经 NSS 解析用户，再做 PAM 密码认证。

### 2.1 本地（PAM、NSS）

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant SSHD as sshd
    participant NSS as NSS
    participant PAM as PAM common-auth-sonic
    participant UNIX as pam_unix
    U->>SSHD: 输入账号与密码
    SSHD->>NSS: getpwnam 解析用户
    NSS-->>SSHD: 来自 /etc/passwd 的条目
    SSHD->>PAM: 发起认证
    PAM->>UNIX: 校验 /etc/shadow
    alt 认证成功
        UNIX-->>PAM: success
        PAM-->>SSHD: 认证通过
        SSHD-->>U: 建立会话
    else 认证失败
        UNIX-->>PAM: fail
        PAM->>PAM: pam_deny 拒绝
        SSHD-->>U: 登录失败
    end
```

### 2.2 远端（以 TACACS+ 为例）

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户
    participant SSHD as sshd
    participant NSS as libnss-tacplus
    participant PAM as PAM common-auth-sonic
    participant PAMT as pam_tacplus
    participant SRV as TACACS+ 服务器
    U->>SSHD: 输入账号与密码
    SSHD->>NSS: getpwnam 解析用户
    NSS->>SRV: authorization 请求取 priv
    SRV-->>NSS: priv 与属性
    NSS-->>SSHD: 映射后的本地影子用户
    SSHD->>PAM: 发起认证
    PAM->>PAMT: 转发凭证
    PAMT->>SRV: 认证请求
    alt 认证通过
        SRV-->>PAMT: Accept
        PAMT-->>PAM: success
        PAM-->>SSHD: 认证通过
        SSHD-->>U: 建立会话并加入映射群组
    else 拒绝或超时
        SRV-->>PAMT: Reject 或 Timeout
        PAMT-->>PAM: fail
        PAM-->>SSHD: 拒绝或按 failthrough 继续下一方法
        SSHD-->>U: 登录失败
    end
```

三种远端方案在 NSS 与 PAM 上的差异：

| 方法 | NSS 如何得到用户 | PAM 认证模块 |
|---|---|---|
| TACACS+ | `getpwnam` 触发 authorization，实时向服务器取 priv | `pam_tacplus` |
| RADIUS | 认证成功后由 `cache_radius` 缓存 MPL，NSS 读缓存 | `pam_radius_auth` |
| LDAP | nslcd 查询目录树 | `pam_ldap` |

### 2.3 备援与穿透机制（Fallback & Failthrough）

| 机制 | 含义 | 现状 |
|---|---|---|
| `failthrough` | 当前方法失败后，继续尝试 `login` 列表中的下一个方法 | 已实现，受 `login` 顺序影响 |
| `fallback` | 远端方法全部失败后回退本机认证 | CLI／YANG 有字段，但 `hostcfgd` 与模板未消费，**目前未落地** |

`failthrough` 的行为取决于 `login` 顺序（`common-auth-sonic.j2:15-29`）：

| login 设定 | failthrough 关闭 | failthrough 开启 |
|---|---|---|
| `tacacs+,local` | TACACS+ 失败即拒绝 | TACACS+ 失败后尝试本机 |
| `local,tacacs+` | 本机失败即拒绝 | 本机失败后尝试 TACACS+ |
| `tacacs+` | 失败即拒绝 | 无下一方法，仍拒绝 |

> 代码依据：`config aaa authentication failthrough` 写入 `AAA|authentication`（`src/sonic-utilities/config/aaa.py:56-69`）；`hostcfgd` 只读取 `failthrough`／`debug`（`hostcfgd:419-431`）；`fallback` 仅在 CLI 写入（`aaa.py:72-85`），未被模板引用。

---

## 3. 动态设置 AAA「验证身份 + 分配权限 + 记录行为」权限

### 3.1 支持的设置

| 场景 | CLI 命令 | 写入 CONFIG_DB |
|---|---|---|
| 服务器 IP 更改 | `config tacacs add/delete`、`config radius add/delete` | `TACPLUS_SERVER`、`RADIUS_SERVER` |
| 认证协议更改 | `config aaa authentication login ...` | `AAA\|authentication` |
| 授权策略开关 | `config aaa authorization ...` | `AAA\|authorization` |
| 审计策略开关 | `config aaa accounting ...` | `AAA\|accounting` |
| 本机密码标准 | `config passw-hardening policies ...` | `PASSW_HARDENING\|POLICIES` |

#### 3.1.1 服务器 IP 更改（命令）

```bash
# TACACS+：新增/删除服务器
config tacacs add 10.0.0.10 --key mysecret --timeout 5 --pri 1
config tacacs delete 10.0.0.10

# RADIUS：新增/删除服务器
config radius add 10.0.0.20 --key mysecret --auth-port 1812 --retransmit 3
config radius delete 10.0.0.20
```

- 写入 `TACPLUS_SERVER|<ip>`／`RADIUS_SERVER|<ip>`（`aaa.py:260-322`、`:507-589`）。
- TACACS+ 可带 `--use-mgmt-vrf`；RADIUS 可带 `--source-interface`，`hostcfgd` 会解析成实际源 IP（`hostcfgd:582-614`）。

#### 3.1.2 认证协议更改（命令）

```bash
# 单方法
config aaa authentication login tacacs+
config aaa authentication login radius
config aaa authentication login ldap
config aaa authentication login local

# 两方法组合，顺序即尝试顺序
config aaa authentication login tacacs+ local
config aaa authentication login local radius

# 恢复默认（local）
config aaa authentication login default
```

- 写入 `AAA|authentication|login`（`aaa.py:123-155`）。
- 结果：`hostcfgd` 重渲染 `/etc/pam.d/common-auth-sonic` 并改写 `/etc/nsswitch.conf`（`hostcfgd:715-783`）。

#### 3.1.3 授权与审计策略开关（命令）

```bash
# 授权：远端逐命令授权 / 本地权限 / 两者并存
config aaa authorization tacacs+
config aaa authorization local
config aaa authorization "tacacs+ local"

# 记账：关闭 / 远端 / 本地 / 两者并存
config aaa accounting disable
config aaa accounting tacacs+
config aaa accounting local
config aaa accounting "tacacs+ local"
```

- 写入 `AAA|authorization|login`、`AAA|accounting|login`（`aaa.py:161-196`）。
- `hostcfgd` 只把它们翻成 `/etc/tacplus_nss.conf` 的开关：`tacacs_authorization`、`local_authorization`、`tacacs_accounting`、`local_accounting`（`hostcfgd:785-811`、`data/templates/tacplus_nss.conf.j2:10-36`）。

底层实际执行者：

| 能力 | 实现 | 说明 |
|---|---|---|
| TACACS+ 逐命令授权 | `bash_tacplus` | 拦截 shell 的每次命令执行，把 `cmd` + 全部 `argv` 发给服务器（`src/tacacs/bash_tacplus/bash_tacplus.c:118`、`:480`） |
| TACACS+ 记账 | `audisp-tacplus` | 监听 auditd 的 `execve`，发 accounting 或写本地 syslog（`src/tacacs/audisp/audisp-tacplus/audisp-tacplus.c:532-537`） |
| RADIUS／LDAP 授权 | 无 | 只有认证 + 特权映射，命令权限退化为 Linux 文件权限 + `sudo` |
| 管理面 RBAC | REST／gNMI | REST 写操作要求 `admin` 群组（`src/sonic-mgmt-framework/rest/server/pamAuth.go:131`）；gNMI 走 gNSI authz |

`bash_tacplus` 的关键分支（`bash_tacplus.c:500-544`）：

- `shell_level > 2` 视为脚本内递归命令，忽略。
- 本地用户直接放行，交给 Linux 权限检查（`:513`）。
- 远端用户启用 `tacacs_authorization` 时先问服务器；若未启用 `local_authorization`，服务器拒绝即阻断。
- `tacacs+ local` 并存时，TACACS+ 拒绝后仍可退回本地权限检查。

### 3.2 如何做到（YANG + ConfigDB + hostcfgd）

配置链路：

```text
config CLI
  → YANG 校验（ValidatedConfigDBConnector）
  → 写入 CONFIG_DB
  → hostcfgd subscribe 到变更
  → 渲染 /etc 下的 PAM、NSS、TACACS+/RADIUS/LDAP 配置文件
  → 下次登录或命令执行时生效
```

- YANG 是数据模型，不是存储：CLI 用 `ValidatedConfigDBConnector` 按 YANG 校验后再写 Redis（`aaa.py:19-40`）。
- `hostcfgd` 订阅的表：`AAA`、`TACPLUS`、`TACPLUS_SERVER`、`RADIUS`、`RADIUS_SERVER`、`LDAP`、`LDAP_SERVER`、`PASSW_HARDENING`（`hostcfgd:2473-2480`）。

配置表与落地文件对照：

| CONFIG_DB 表 | 渲染出的文件 | 负责代码 |
|---|---|---|
| `AAA\|authentication` | `/etc/pam.d/common-auth-sonic`、`/etc/nsswitch.conf` | `hostcfgd:715-783` |
| `AAA\|authorization`／`accounting` | `/etc/tacplus_nss.conf` | `hostcfgd:785-816` |
| `TACPLUS`、`TACPLUS_SERVER` | `common-auth-sonic`、`tacplus_nss.conf` | `hostcfgd:648-665`、`:801-816` |
| `RADIUS`、`RADIUS_SERVER` | `common-auth-sonic`、`radius_nss.conf`、`/etc/pam_radius_auth.d/*.conf` | `hostcfgd:667-703`、`:818-837` |
| `LDAP`、`LDAP_SERVER` | `/etc/ldap/ldap.conf`、`/etc/nslcd.conf` | `hostcfgd:854-863` |
| `PASSW_HARDENING\|POLICIES` | `/etc/pam.d/common-password`、`/etc/login.defs` | `hostcfgd:912-958` |

#### 3.2.1 远端验证的配置下发流程（以认证协议更改为例）

下面以「把认证协议从 `local` 改成 `tacacs+`」为例，走一遍配置下发到生效的完整链路。重点在最后一步：`hostcfgd` 只负责把 CONFIG_DB 翻译成文件，**真正读新配置的是 NSS 与 PAM**——NSS 决定「这个用户是谁、映射到哪个本地账号」，PAM 决定「密码用哪种方式验」。

```mermaid
sequenceDiagram
    autonumber
    participant Admin as 管理员
    participant CLI as config CLI
    participant DB as CONFIG_DB
    participant HCFG as hostcfgd
    participant FS as /etc 配置文件
    participant SSHD as sshd
    participant NSS as NSS
    participant PAM as PAM
    participant SRV as TACACS+ 服务器
    Admin->>CLI: config aaa authentication login tacacs+
    CLI->>DB: YANG 校验后写 AAA 表 login=tacacs+
    DB-->>HCFG: subscribe 变更通知
    HCFG->>FS: 渲染 common-auth-sonic（改走 pam_tacplus）
    HCFG->>FS: 改写 nsswitch.conf（passwd 插入 tacplus）
    Note over FS: 只改文件，当前会话不受影响
    Admin->>SSHD: 下一次 SSH 登录
    SSHD->>NSS: getpwnam 解析用户
    NSS->>FS: 读取新的 nsswitch.conf
    NSS->>SRV: TACACS+ authorization 取 priv
    SRV-->>NSS: priv 与属性
    NSS-->>SSHD: 映射后的本地影子用户
    SSHD->>PAM: 发起认证
    PAM->>FS: 读取新的 common-auth-sonic
    PAM->>SRV: pam_tacplus 认证
    alt 认证通过
        SRV-->>PAM: Accept
        PAM-->>SSHD: 认证通过
        SSHD-->>Admin: 登录成功
    else 拒绝或超时
        SRV-->>PAM: Reject 或 Timeout
        PAM-->>SSHD: 认证失败
        SSHD-->>Admin: 登录失败
    end
```

不同 `login` 设置下，NSS 与 PAM 各自读取的文件和校验路径：

| 设置的 login | NSS 读取／行为 | PAM 读取／校验路径 |
|---|---|---|
| `local` | `nsswitch.conf` 不含远端模块，只查 `/etc/passwd` | `common-auth-sonic` 走 `pam_unix` |
| `tacacs+` | `nsswitch.conf` 插入 `tacplus`；`getpwnam` 向服务器取 priv 并映射 | 走 `pam_tacplus` |
| `radius` | `nsswitch.conf` 插入 `radius`；读缓存 MPL 做映射 | 走 `pam_radius_auth` |
| `ldap` | `nsswitch.conf` 插入 `ldap`；由 nslcd 查目录树 | 走 `pam_ldap` |
| 组合（如 `tacacs+ local`） | 按顺序同时挂载对应模块 | 按顺序依次尝试，受 `failthrough` 控制 |

上例 `local → tacacs+` 前后的实际差别：

| 阶段 | NSS | PAM |
|---|---|---|
| 改前 `login=local` | 只查 files（`/etc/passwd`） | `pam_unix` 校验 `/etc/shadow` |
| 改后 `login=tacacs+` | `passwd` 行插入 `tacplus`，`getpwnam` 向服务器取 priv | `pam_tacplus` 向服务器认证 |

所以「配置下发」只是改文件；真正切换校验方式，是 NSS／PAM 在**下一次登录**读到新文件后，按 `login` 选择对应的模块与顺序。

补充：TACACS+ 配置变更后 `hostcfgd` 会 SIGHUP `audisp-tacplus` 让其热加载（`hostcfgd:483-493`）。

#### 3.2.2 本机验证（PasswHardening）

```mermaid
sequenceDiagram
    autonumber
    participant Admin as 管理员
    participant CLI as config passw-hardening
    participant DB as PASSW_HARDENING POLICIES
    participant HCFG as hostcfgd PasswHardening
    participant PAM as /etc/pam.d/common-password
    participant DEF as /etc/login.defs 与 chage
    Admin->>CLI: 设置 state、len_min、字符类别、历史次数
    CLI->>DB: 写入密码策略
    DB-->>HCFG: subscribe 变更通知
    HCFG->>PAM: 渲染 pam_pwquality 与 pam_pwhistory
    HCFG->>DEF: 写 PASS_MAX_DAYS 与 PASS_WARN_AGE
    HCFG->>DEF: 对既有用户执行 chage
    Note over PAM,DEF: 仅影响本机密码修改，不影响 TACACS+/RADIUS/LDAP 的远端密码
```

- 复杂度校验由 `pam_pwquality`／`pam_pwhistory` 在改密时执行（`/etc/pam.d/common-password`，模板 `common-password.j2:27-35`）。
- 有效期写 `/etc/login.defs`（新用户）并用 `chage` 套到既有用户（`hostcfgd:946-958`）。

---

## 4. 附录

### 4.1 风险与限制

| 项 | 现象 | 说明 |
|---|---|---|
| 共享密钥暴露 | TACACS+ passkey 明文写入权限 `0644` 的 `/etc/pam.d/common-auth-sonic` | 模板直接输出 `secret=`（`common-auth-sonic.j2:18`），文件 `chmod 0644`（`hostcfgd:730`）；RADIUS 反而用 `0600` 独立文件 |
| ConfigDB 明文 | passkey 以明文存于 `TACPLUS`／`RADIUS` 表 | 日志仅做 `obfuscate` 遮蔽，不加密存储（`hostcfgd:2306`） |
| `fallback` 未落地 | CLI／YANG 可配，但运行时不用 | 只有 `failthrough` 生效 |
| 命令授权可绕过 | 授权依赖 bash 外挂 | 非 bash shell 或直接 `execve` 不经过 `bash_tacplus`，仍有 Linux 权限兜底 |
| nsswitch 改写脆弱 | 用 `sed` 字符串插入/移除 `tacplus`／`radius`／`ldap` | 格式敏感，易受行内容变动影响（`hostcfgd:754-783`） |
| 授权粒度不对称 | 仅 TACACS+ 有逐命令授权 | RADIUS／LDAP 只有认证与特权映射 |

### 4.2 关键表／文件／进程对照

| CONFIG_DB 表 | 关键 `/etc` 文件 | 进程/模块 |
|---|---|---|
| `AAA` | `/etc/pam.d/common-auth-sonic`、`/etc/nsswitch.conf` | `hostcfgd`、PAM、NSS |
| `TACPLUS`、`TACPLUS_SERVER` | `/etc/tacplus_nss.conf`、`common-auth-sonic` | `pam_tacplus`、`libnss-tacplus`、`bash_tacplus`、`audisp-tacplus` |
| `RADIUS`、`RADIUS_SERVER` | `/etc/radius_nss.conf`、`/etc/pam_radius_auth.d/*.conf` | `pam_radius_auth`、`libnss-radius`、`aaastatsd` |
| `LDAP`、`LDAP_SERVER` | `/etc/ldap/ldap.conf`、`/etc/nslcd.conf` | `pam_ldap`、`nslcd` |
| `PASSW_HARDENING` | `/etc/pam.d/common-password`、`/etc/login.defs` | `pam_pwquality`、`pam_pwhistory`、`chage` |

### 4.3 缩写表

| 缩写 | 全称 | 一句话解释 |
|---|---|---|
| AAA | Authentication, Authorization, Accounting | 认证、授权、记账的总称 |
| PAM | Pluggable Authentication Modules | 应用的认证插槽框架 |
| NSS | Name Service Switch | 账号/群组的查询与映射框架 |
| TACACS+ | Terminal Access Controller Access-Control System Plus | 思科系的 AAA 协议，支持逐命令授权 |
| RADIUS | Remote Authentication Dial-In User Service | 常见的远端认证与计费协议 |
| LDAP | Lightweight Directory Access Protocol | 目录服务协议，用户是树上的条目 |
| MPL | Management-Privilege-Level | RADIUS 回传的管理特权等级 |
| RBAC | Role-Based Access Control | 基于角色的管理面权限控制 |
