> **2026-10-20 master 审计：** 已将原版工作区后续修复归档到 master；原版最后一次四 ASIC 打包仍在 Redis/`show version` 检查失败，不能将部分镜像文件当成全量构建成功。最新落地清单、子模块恢复和验收边界见 [原版修复入口](tools/buildfix/README.md)。本文后半段 Ubuntu 记录只适用于 Ubuntu 分支。

# 构建错误分析与修复记录

> 2026-10-14 补充：本文保留历史排查记录，不代表当前工作区已完成全量构建。Bullseye 软件源以错误八为准，错误四至六的中间方案不要叠加执行；错误十关于设备目录自动触发重打包的判断，以错误十一修正为准。新增错误十二至十六记录后续问题。截至本次检查，OpenSSH 和 Net-SNMP 已通过对应构建/安装阶段，SWSS 后续按用户要求配置为临时跳过测试，完整仿真镜像尚未验证成功。

## 错误现象

```
make[1]: Leaving directory '/home/xiaozhen/sonic-kvm/sonic-buildimage'
make: *** [Makefile:91: init] Error 2
```

运行 `make -f Makefile.work init` 时的实际报错：

```
Makefile.work:99: *** Please install j2cli (sudo pip install j2cli).  Stop.
```

## 根因分析

1. `Makefile` 的 `init` 目标会调用 `make -f Makefile.work init`（`Makefile:91`）。

2. `Makefile.work` 在解析阶段（第 96-100 行）会检查 j2cli 是否可用：

   ```makefile
   J2_VER := $(shell j2 --version 2>&1 | grep j2cli | awk '{printf $$2}')
   ifeq ($(J2_VER),)
   $(error Please install j2cli (sudo pip install j2cli))
   endif
   ```

3. 主机上未安装 `j2` 命令，因此该检查失败并导致构建中止。

4. 即使安装 j2cli，在 Python 3.14 环境下仍会报错：

   ```
   ModuleNotFoundError: No module named 'imp'
   ```

   原因：`j2cli 0.3.10` 的 `cli.py` 第 8 行 `import imp, inspect`，
   而 Python 3.12+ 已移除 `imp` 模块。

## 修复步骤

1. 引导安装 pip（用户级，避免 sudo）：

   ```shell
   cd /tmp
   curl -sS -o get-pip.py https://bootstrap.pypa.io/get-pip.py
   python3 get-pip.py --user --break-system-packages
   ```

2. 安装 j2cli：

   ```shell
   export PATH="$HOME/.local/bin:$PATH"
   pip install --user --break-system-packages j2cli
   ```

3. 添加 `imp` 兼容 shim：
   在 `~/.local/lib/python3.14/site-packages/imp.py` 中提供 `load_source` 实现，
   使用 `importlib.util.spec_from_file_location` 替代已移除的 `imp.load_source`。

4. 确保 `~/.local/bin` 在 PATH 中：
   - `~/.profile` 已包含 `.local/bin` 的 PATH 逻辑。
   - 在 `~/.bashrc` 中补充相同的 PATH 逻辑（针对交互式非登录 shell）。

## 验证结果

- `j2 --version` 输出：`j2cli 0.3.10, Jinja2 3.1.6`
- `make init` 成功执行，无报错。

## 备注

- 官方文档（`README.md`）建议使用 `sudo apt install python3-pip; pip3 install --user j2cli`，
  但在 Python 3.14 环境中仍需额外的 `imp` shim 修复。
- 构建主机操作系统为 Ubuntu 26.04（Resolute Raccoon），Python 3.14.4，
  与官方推荐（Ubuntu 20.04）存在差异，后续构建如遇其他依赖问题需注意版本兼容性。

---

# 错误二：Debian buster security 仓库无 Release 文件

## 错误现象

```
E: The repository 'http://debian-archive.trafficmanager.net/debian-security buster/updates Release' does not have a Release file.
```

## 根因分析

Debian buster 已结束生命周期（EOL），其 main 仓库已归档至 `archive.debian.org`，
但 `scripts/build_mirror_config.sh` 只把 buster 的 main 镜像切换到了
`archive.debian.org/debian/`，而 security 镜像仍指向
`debian-archive.trafficmanager.net/debian-security/`。

该地址上的 `buster/updates` 目录已不存在（返回 404）：

```
curl -sSI http://debian-archive.trafficmanager.net/debian-security/dists/buster/updates/Release
# HTTP/1.1 404 Not Found
```

正确的归档地址（返回 200）：

```
curl -sSI http://archive.debian.org/debian-security/dists/buster/updates/Release
# HTTP/1.1 200 OK
```

## 修复内容

1. `scripts/build_mirror_config.sh`：为 buster 同时切换 security 镜像：

   ```sh
   if [ "$DISTRIBUTION" == "buster" ]; then
       DEFAULT_MIRROR_URLS=http://archive.debian.org/debian/
       DEFAULT_MIRROR_SECURITY_URLS=http://archive.debian.org/debian-security/
   fi
   ```

2. `sonic-slave-buster/sources.list.amd64`：将 security 行由
   `debian-archive.trafficmanager.net/debian-security/` 改为
   `archive.debian.org/debian-security/`。

## 验证结果

重新运行 `scripts/build_mirror_config.sh /tmp/test amd64 buster` 生成的
`sources.list.amd64` 已正确指向 `archive.debian.org/debian-security/ buster/updates`。

---

# 错误三：Go 1.15.15 下载失败（storage.googleapis.com 返回 403）

## 错误现象

```
Error response from daemon: pull access denied for sonic-slave-buster, repository does not exist or may require 'docker login'
Error response from daemon: No such container: sonic-slave-buster-1a87ff4588f
Error response from daemon: No such container: sonic-slave-buster-1a87ff4588f
Error response from daemon: No such container: sonic-slave-buster-1a87ff4588f
```

查看构建日志 `sonic-slave-buster/sonic-slave-buster_<tag>.log`，真正的失败点是：

```
Step 22/87 : RUN export VERSION=1.15.15 && wget https://storage.googleapis.com/golang/go$VERSION.linux-amd64.tar.gz ...
get_url_version https://storage.googleapis.com/golang/go1.15.15.linux-amd64.tar.gz failed
The command '/bin/sh -c ...' returned a non-zero code: 1
```

## 根因分析

1. `sonic-slave-buster/Dockerfile.j2` 从 `https://storage.googleapis.com/golang/`
   下载 Go 1.15.15，该地址对旧版本已返回 403：

   ```sh
   curl -sSI https://storage.googleapis.com/golang/go1.15.15.linux-amd64.tar.gz
   # HTTP/1.1 403 Forbidden
   ```

2. Go 官方下载域名 `dl.google.com/go/` 仍然保留旧版本（返回 200）：

   ```sh
   curl -sSI https://dl.google.com/go/go1.15.15.linux-amd64.tar.gz
   # HTTP/1.1 200 OK
   ```

3. 由于 `DOCKER_SLAVE_BASE_BUILD` 通过 `2>&1 | tee` 记录日志（管道掩盖了
   退出码），docker build 失败后 `collect_docker_version_files.sh` 仍继续执行，
   尝试从不存在的 `sonic-slave-buster:<tag>` 镜像创建容器，从而触发
   `pull access denied` 和 `No such container` 的连锁报错。

## 修复内容

将 Go 下载域名 `storage.googleapis.com/golang` 统一替换为 `dl.google.com/go`，
涉及文件：

- `sonic-slave-buster/Dockerfile.j2`
- `sonic-slave-buster/Dockerfile`（生成的 Dockerfile）
- `sonic-slave-stretch/Dockerfile.j2`
- `sonic-slave-jessie/Dockerfile.j2`
- `src/sonic-restapi/Dockerfile.build`
- `files/build/versions/default/versions-web`

## 验证结果

| 地址 | 结果 |
| --- | --- |
| `storage.googleapis.com/golang/go1.15.15.linux-amd64.tar.gz` | 403 Forbidden |
| `dl.google.com/go/go1.15.15.linux-amd64.tar.gz` | 200 OK |
| `dl.google.com/go/go1.15.15.linux-arm64.tar.gz` | 200 OK |
| `dl.google.com/go/go1.15.15.linux-armv6l.tar.gz` | 200 OK |

---

# 错误四：bullseye-backports 仓库无 Release 文件

## 错误现象

```
Unable to find image 'sonic-slave-bullseye:18323cbc7a4' locally
Error response from daemon: pull access denied for sonic-slave-bullseye, repository does not exist or may require 'docker login'
Error response from daemon: No such container: sonic-slave-bullseye-18323cbc7a4
```

查看日志 `sonic-slave-bullseye/sonic-slave-bullseye_<tag>.log`，真正的失败点是：

```
Err:5 http://debian-archive.trafficmanager.net/debian bullseye-backports Release
  404  Not Found
E: The repository 'http://debian-archive.trafficmanager.net/debian bullseye-backports Release' does not have a Release file.
```

连锁的 `pull access denied` / `No such container` 报错与错误三同理
（base 镜像 build 失败后 `collect_docker_version_files.sh` 仍尝试从不存在的镜像创建容器）。

## 根因分析

Debian 11 bullseye 已于 2026-08 结束 LTS，`bullseye-backports` 被归档，
`debian-archive.trafficmanager.net` 与 `deb.debian.org` 均已移除该目录（404），
仅 `archive.debian.org` 仍然保留：

| 地址 | 结果 |
| --- | --- |
| `debian-archive.trafficmanager.net/debian/dists/bullseye-backports/Release` | 404 |
| `deb.debian.org/debian/dists/bullseye-backports/Release` | 404 |
| `archive.debian.org/debian/dists/bullseye-backports/Release` | 200 |

注意：`bullseye-security` 尚未移动到 `archive.debian.org`（仍为 404），
因此 security 仍需保留在 `debian-archive.trafficmanager.net`。

## 修复内容

`scripts/build_mirror_config.sh`：为 bullseye 将 main 镜像切换至 archive.debian.org，
同时移除 security 源（详见下文的错误五）：

```sh
if [ "$DISTRIBUTION" == "bullseye" ]; then
    DEFAULT_MIRROR_URLS=http://archive.debian.org/debian/
    DEFAULT_MIRROR_SECURITY_URLS=
fi
```

同时更新 `sonic-slave-bullseye/sources.list.amd64`。

---

# 错误五：bullseye-security 的 .deb 包无法下载（404）

## 检查结论

按用户要求检查 `bullseye-security` 的实际 .deb 包下载情况，结果：

| 地址（以 `389-ds_1.4.4.11-2+deb11u1_all.deb` 为例） | 结果 |
| --- | --- |
| `debian-archive.trafficmanager.net/debian-security/pool/updates/main/...` | 404 |
| `deb.debian.org/debian-security/pool/updates/main/...` | 404 |
| `security.debian.org/debian-security/pool/updates/main/...` | 404 |
| `archive.debian.org/debian-security/...` | 404（目录尚无 bullseye） |
| `snapshot.debian.org/archive/debian-security/<ts>/pool/updates/main/...` | 404 |

注意：`Release` 和 `Packages.gz` 索引仍然可访问（200），但索引指向的
`pool/updates/main/...` .deb 文件已全部 404（bullseye LTS 已结束，安全包被下线）。

## 替代方案与最终结论

尝试 `snapshot.debian.org`：其 debian-security 归档的最新快照为 `2026-09-27`，
索引存在，但 pool 目录同样缺失最新的 LTS 安全包（如 `pool/updates/main/3/389-ds-base/`）。

**关键发现**：bullseye 归档时，此前的大部分安全更新（版本带 `+deb11uN` 后缀）已被
并入 `archive.debian.org/debian bullseye` 主仓库。例如：

- `libzmq5 4.3.4-1+deb11u1`
- `zlib1g 1:1.2.11.dfsg-2+deb11u2`
- `libyzj2 2.1.0-3+deb11u2`

因此不再需要 `bullseye-security` 源，直接依赖 `archive.debian.org` 的 main 即可。

## 修复内容

1. `scripts/build_mirror_config.sh`：bullseye 分支增加 `DEFAULT_MIRROR_SECURITY_URLS=`
   （置空），并保留 `DEFAULT_MIRROR_URLS=http://archive.debian.org/debian/`。

2. `files/apt/sources.list.j2`：security 循环体增加 `{% if mirror_url %}` 守卫，
   以便 `MIRROR_SECURITY_URLS` 为空时不生成任何 security 行（对其它发行版无影响）。

3. `sonic-slave-bullseye/sources.list.amd64`：移除 bullseye-security 两行。

## 验证结果

重新生成的结果（bullseye 仅保留 main/updates/backports，无 security 行）：

```
deb [arch=amd64] http://archive.debian.org/debian/ bullseye main contrib non-free
deb [arch=amd64] http://archive.debian.org/debian/ bullseye-updates main contrib non-free
deb [arch=amd64] http://archive.debian.org/debian/ bullseye-backports main contrib non-free
```

同时确认 `archive.debian.org/debian/pool/main/...` 的 .deb 可正常下载（200），
而 buster / bookworm 的 sources.list 生成结果不受影响。

---

# 错误六：bullseye 基础镜像包版本与归档源不匹配（`held broken packages`）

## 错误现象

移除 security/backports 后重新构建，`apt-get install` 仍失败：

```
E: Unable to correct problems, you have held broken packages.
...
 libssl-dev : Depends: libssl1.1 (= 1.1.1w-0+deb11u1) but 1.1.1w-0+deb11u2 is to be installed
 libudev-dev : Depends: libudev1 (= 247.3-7+deb11u5) but 252.29-1~deb12u1~bpo11+1 is to be installed
 libsystemd-dev : Depends: libsystemd0 (= 247.3-7+deb11u5)
 perl : Depends: perl-base (= 5.32.1-4+deb11u3) but 5.32.1-4+deb11u4 is to be installed
 ...
```

## 根因分析

1. **基础镜像太新**：`FROM publicmirror.azurecr.io/debian:bullseye@sha256:e5bfb...`
   的构建时间为 `2025-01-13`（Debian 11.11），预装了 LTS 安全更新，例如：

   | 包 | 基础镜像 (2025-01) |
   | --- | --- |
   | libssl1.1 | 1.1.1w-0+deb11u2 |
   | libudev1 / libsystemd0 | 247.3-7+deb11u6 |
   | perl-base | 5.32.1-4+deb11u4 |
   | libcom-err2 | 1.46.2-2+deb11u1 |

2. **archive.debian.org 的 bullseye main 冻结在旧版本**（regular support 结束，
   LTS 更新不在 main 里）：

   | 包 | archive.debian.org main |
   | --- | --- |
   | libssl1.1 | 1.1.1w-0+deb11u1 |
   | libudev1 / libsystemd0 | 247.3-7+deb11u5 |
   | perl-base | 5.32.1-4+deb11u3 |
   | libcom-err2 | 1.46.2-2 |

   版本错位导致 `libssl-dev`（main 里为 u1）等 dev 包依赖的旧版运行时库与
   基础镜像里已预装的新版冲突。

3. **backports 污染**：`bullseye-backports` 里的 systemd 252
   （`252.29-1~deb12u1~bpo11+1`）等 bookworm 回植包进一步破坏依赖解析。

## 修复内容

让 bullseye 的 security 源指向与基础镜像匹配的 snapshot.debian.org 快照
（`20250113T000000Z`），并移除 backports 源：

1. `scripts/build_mirror_config.sh`：

   ```sh
   if [ "$DISTRIBUTION" == "bullseye" ]; then
       DEFAULT_MIRROR_URLS=http://archive.debian.org/debian/
       DEFAULT_MIRROR_SECURITY_URLS=http://snapshot.debian.org/archive/debian-security/20250113T000000Z/
   fi
   ```

2. `files/apt/sources.list.j2`：
   - bullseye 不生成 `-backports` 行；
   - bullseye 的 security 使用 `bullseye-security/updates` 布局
     （snapshot 的 Components 为 `updates/main updates/contrib updates/non-free`）。

3. `sonic-slave-bullseye/sources.list.amd64` 同步更新。

## 验证结果

生成的 bullseye sources.list：

```
deb [arch=amd64] http://archive.debian.org/debian/ bullseye main contrib non-free
deb [arch=amd64] http://archive.debian.org/debian/ bullseye-updates main contrib non-free
deb [arch=amd64] http://snapshot.debian.org/archive/debian-security/20250113T000000Z/ bullseye-security/updates main contrib non-free
```

在基础镜像容器中实测 `apt-get install libssl-dev libudev-dev comerr-dev perl
python2.7 libsystemd-dev` 全部成功（配合已有的 `no-check-valid-until` 和 http 方式，
避免基础镜像无 ca-certificates 导致的 https 证书校验失败）。

---

# 错误七：平台镜像构建时 sonicstorage 下载 403（`get_url_version ... failed`）

## 错误现象

三个 sonic-slave 镜像成功后，进入平台组件编译阶段（`slave.mk`）时报错：

```
mkdir: cannot create directory '/vcache/sonic-slave-bullseye/web': Permission denied
get_url_version https://sonicstorage.blob.core.windows.net/debian/pool/main/liby/libyang/libyang2_2.1.148-0.2.dsc failed
make[1]: *** [Makefile:20: /sonic/target/debs/bullseye/libyang2t64_2.1.148-0.2_amd64.deb] Error 1
```

## 根因分析

`sonicstorage.blob.core.windows.net` 是 SONiC 社区存放 Debian 源码包/二进制的
Azure 存储，现已被关闭了匿名公共访问：

```sh
curl -sSI https://sonicstorage.blob.core.windows.net/debian/pool/main/liby/libyang/libyang2_2.1.148-0.2.dsc
# HTTP/1.1 403 This request is not authorized by network security perimeter ...
```

对所有 `sonicstorage` 路径均返回 403，导致所有依赖它的组件
（libyang2、libyang1、socat、snmpd/net-snmp、thrift、swig、lldpd、ixgbe、
sonic-linux-kernel 等）下载源码失败。

## 修复内容

SONiC 的另一个镜像 `packages.trafficmanager.net` 仍可访问，并镜像了
sonicstorage 的全部内容（对应关系为 `sonicstorage.../` → `packages.trafficmanager.net/public/`，
其中 sonics{torage 里已带 `public/` 的路径不重复叠加）。统一替换涉及：

- `src/{libyang2,libyang1,socat,snmpd,thrift,swig,lldpd,ixgbe,sonic-linux-kernel}/Makefile`
- `rules/sonic-fips.mk`、`get_docker-base.sh`、`build_debian.sh`
- `dockers/docker-base-buster|stretch|docker-sonic-mgmt/Dockerfile.j2`
- `sonic-slave-{stretch,bullseye,bookworm}/Dockerfile.j2`
- `platform/{vs,vpp,broadcom,nephos}/*.mk`、`platform/components/*.mk`
- `files/build/versions/default/versions-web` 及各 `sonic-slave-*/buildinfo/versions/versions-web`

替换规则（sed）：

```sh
sed -i -e 's#sonicstorage\.blob\.core\.windows\.net/public/#packages.trafficmanager.net/public/#g' \
       -e 's#sonicstorage\.blob\.core\.windows\.net/#packages.trafficmanager.net/public/#g' <files...>
```

## 验证结果

替换后的关键 URL 均返回 200：

| 包 | 新 URL | 结果 |
| --- | --- | --- |
| libyang2 | `packages.trafficmanager.net/public/debian/pool/main/liby/libyang/libyang2_2.1.148.orig.tar.xz` | 200 |
| socat | `.../public/debian/socat_1.7.4.1.orig.tar.gz` | 200 |
| linux kernel | `.../public/debian-security/pool/updates/main/l/linux/linux_6.1.94.orig.tar.xz` | 200 |
| net-snmp | `.../public/debian/pool/main/n/net-snmp/net-snmp_5.9.3+dfsg-2.dsc` | 200 |
| thrift/swig/lldpd/ixgbe | 对应 `.../public/...` 路径 | 200 |

> 注：`/vcache` 的 `Permission denied` 是 SONiC 全局缓存目录权限问题（默认
> `SONIC_VERSION_CACHE_SOURCE=/vcache`，普通用户无 `/` 写权限），与本次 403 错误
> 是两个独立问题，均不影响 `packages.trafficmanager.net` 下载修复后的构建。

---

# 错误八：docker-base-bullseye 缺少 bullseye-backports 源

## 错误现象

修复 sonicstorage 403 后，构建继续到 `docker-base-bullseye` 镜像时失败：

```
Step 19/41 : RUN apt-get -t bullseye-backports -y install rsyslog
E: The value 'bullseye-backports' is invalid for APT::Default-Release as such a release is not available in the sources
The command '/bin/sh -c apt-get -t bullseye-backports -y install rsyslog' returned a non-zero code: 100
```

## 根因分析

`dockers/docker-base-bullseye/Dockerfile.j2` 里有：

```dockerfile
# default rsyslog version is 8.2110.0 which has a bug on log rate limit,
# use backport version 8.2206.0-1~bpo11+1
RUN apt-get -t bullseye-backports -y install rsyslog
```

它需要 `bullseye-backports` 源来安装 backports 版 rsyslog。

但在错误六中为规避「backports 里 systemd 252 污染」而**移除了 bullseye 的
backports 源**，导致这里 `-t bullseye-backports` 找不到该 release。

实际上这是过度修复：`archive.debian.org` 的 bullseye-backports `Release` 文件
本身带 `NotAutomatic: yes`（标准 backports 行为），默认不会污染依赖解析。错误六
真正的根因是 security 源（基础镜像版本 vs 归档版本不匹配），而非 backports。

## 修复内容

恢复 bullseye 的 backports 源（保留错误六中 security 用 snapshot 的修复）：

1. `files/apt/sources.list.j2`：移除 backports 行对 bullseye 的跳过条件。
2. `sonic-slave-bullseye/sources.list.amd64`：恢复 backports 行。

## 验证结果

在基础镜像容器中，用「main/updates/backports(archive) + security(snapshot)」的
sources.list 实测：
- `apt-get install libssl-dev libudev-dev comerr-dev perl python2.7 libsystemd-dev` 成功；
- `apt-get -t bullseye-backports install rsyslog` 成功。

生成的 bullseye sources.list：

```
deb [arch=amd64] http://archive.debian.org/debian/ bullseye main contrib non-free
deb [arch=amd64] http://archive.debian.org/debian/ bullseye-updates main contrib non-free
deb [arch=amd64] http://archive.debian.org/debian/ bullseye-backports main contrib non-free
deb [arch=amd64] http://snapshot.debian.org/archive/debian-security/20250113T000000Z/ bullseye-security/updates main contrib non-free
```

---

# 错误九：ot-vs 多 ASIC 的 ONIE 恢复 ISO 未下载（`Could not open ... No such file`）

## 错误现象

构建 `target/sonic-ot-vs.img.gz` 时，单 ASIC KVM 镜像生成成功后，在 4-asic 阶段失败：

```
kvm: -cdrom target/files/bookworm/onie-recovery-x86_64-ot_kvm_x86_64_4_asic-r0.iso:
      Could not open 'target/files/bookworm/onie-recovery-x86_64-ot_kvm_x86_64_4_asic-r0.iso': No such file or directory
ERROR: kvm died.
[  FAIL LOG END  ] [ target/sonic-ot-vs.img.gz ]
```

同时 `target/files/bookworm/` 下只有单 ASIC 的
`onie-recovery-x86_64-ot_kvm_x86_64-r0.iso`，缺少 `..._4_asic-r0.iso` 与 `..._6_asic-r0.iso`。

## 根因分析

1. `rules/config` 中 `BUILD_MULTIASIC_KVM = y`，`build_image.sh` 的
   `generate_kvm_image` 会依次生成单 / 4 / 6 ASIC 三个 KVM 镜像，每个都需要
   对应的 ONIE 恢复 ISO（`RECOVERY_ISO=$onie_recovery_kvm_{4,6}asic_image`）。

2. 平台 `platform/ot-vs/kvm-image.mk` 里 `$(SONIC_KVM_IMAGE)_FILES` 只声明了
   `$(ONIE_RECOVERY_IMAGE)`（单 ASIC），导致 4/6 ASIC 的 ISO 不是该目标的前置依赖，
   从未被下载（对比 `platform/vs/kvm-image.mk` 则同时声明了三个）。

3. `slave.mk` 中导出 `onie_recovery_kvm_6asic_image` 时存在笔误，错误地引用了
   `ONIE_RECOVERY_KVM_4ASIC_IMAGE`：

   ```make
   export onie_recovery_kvm_6asic_image="$(FILES_PATH)/$(ONIE_RECOVERY_KVM_4ASIC_IMAGE)"
   ```

## 修复内容

1. `platform/ot-vs/kvm-image.mk`：`_FILES` 加入 4/6 ASIC 恢复镜像：

   ```make
   $(SONIC_KVM_IMAGE)_FILES = $(ONIE_RECOVERY_IMAGE) $(ONIE_RECOVERY_KVM_4ASIC_IMAGE) $(ONIE_RECOVERY_KVM_6ASIC_IMAGE)
   ```

2. `slave.mk`：修正 6asic 环境变量引用：

   ```make
   export onie_recovery_kvm_6asic_image="$(FILES_PATH)/$(ONIE_RECOVERY_KVM_6ASIC_IMAGE)"
   ```

## 验证结果

两个缺失的 ISO 均可从 `https://github.com/sonic-otn/ot_kvm_onie/releases/download/v1.0/`
下载（HEAD 返回 200）；重新构建时 make 会自动补下缺失的 ISO。

> 注：目标文件 `target/sonic-ot-vs.img.gz` 在失败前已被部分生成，make 仅按时间戳判断，
> 会误报 `up to date`。需先 `make target/sonic-ot-vs.img.gz-clean`（或 `rm -f` 该文件）
> 再重新构建。

---

# 错误十：6-asic KVM 镜像安装被拒（`different ASIC type`）

## 错误现象

修复错误九后，4-asic 镜像成功，但 6-asic 镜像在安装阶段反复失败：

```
ONIE Installer: platform: x86_64-ot-vs-r0
onie_platform: x86_64-ot_kvm_x86_64_6_asic-r0
The image you're trying to install is of a different ASIC type as the running platform's ASIC
Failure: Unable to install image: file://dev/vdb/onie-installer.bin
```

随后 ONIE 进入发现循环无限重试，直至 `install_sonic.py` 的 `pexpect` 超时（3600s）。

## 根因分析

1. `installer/install.sh` 在 `install_env=onie` 时会校验
   `grep -Fxq "$onie_platform" platforms_asic`，不在列表则报上述错误。

2. `platforms_asic` 由 `build_image.sh` 的 `generate_device_list` 扫描
   `device/<vendor>/<platform>` 下含 `platform_asic` 文件的目录生成。

3. 仓库 `device/virtual-ot/` 下缺少 `x86_64-ot_kvm_x86_64_6_asic-r0/` 目录
   （只有 `x86_64-ot_kvm_x86_64-r0` 和 `x86_64-ot_kvm_x86_64_4_asic-r0`），
   导致 `x86_64-ot_kvm_x86_64_6_asic-r0` 不在 `platforms_asic` 中。

## 修复内容

新建 `device/virtual-ot/x86_64-ot_kvm_x86_64_6_asic-r0/`，内容镜像 4-asic 目录
（`platform_asic` 内容为 `ot-vs`）：

```sh
cp -a device/virtual-ot/x86_64-ot_kvm_x86_64_4_asic-r0 \
      device/virtual-ot/x86_64-ot_kvm_x86_64_6_asic-r0
```

`sonic-device-data` 的依赖（`rules/sonic-device-data.dep` 中
`DEP_FILES += $(shell find device ...)`）会自动检测到新目录并触发重打包，
将新平台目录打进镜像。

## 验证结果

重新构建后 `different ASIC type` 错误消失，三个 KVM 镜像均成功生成：

| 镜像 | 结果 |
| --- | --- |
| `sonic-ot-vs.img.gz`（单 ASIC） | 成功 |
| `sonic-4asic-ot-vs.img.gz` | 成功 |
| `sonic-6asic-ot-vs.img.gz` | 成功 |

> 附注：`check_install.py` 阶段 `show version` 会打印
> `OSError: Failed to locate platform directory` 的 traceback（单/4-asic 同样出现），
> `check_install.py` 不做强校验、最终 `exit 0`，不影响构建产物；但该错误在设备运行时
> 会让 `show platform summary` 等命令报错，真正根因与修复见错误十一。

---

# 错误十一：镜像缺失 ot 平台目录（`show platform summary` 报 failed to locate platform directory）

## 错误现象

在 SONiC 设备 console 里执行 `show platform summary` 报错：

```
OSError: Failed to locate platform directory
```

（错误十附注里记为"非致命告警"的同一 traceback 即来自此处。）

## 根因分析

1. `sonic_py_common/device_info.py` 的 `get_path_to_platform_dir()` 按
   `onie_platform`（来自 `/host/machine.conf`，例如 `x86_64-ot_kvm_x86_64-r0`）
   拼出 `/usr/share/sonic/device/<platform>` 并检查目录是否存在，不存在则抛
   `OSError("Failed to locate platform directory")`。

2. 镜像里的 `/usr/share/sonic/device/` 由 `sonic-device-data` 这个 deb 提供，
   其 Makefile 执行 `cp -r -L ../../../device/*/* ./device/`，把
   `device/<vendor>/<platform>` 全部打进包。

3. 该 deb 的打包时间（9-28）早于 `x86_64-ot_kvm_x86_64-r0` 与
   `x86_64-ot_kvm_x86_64_6_asic-r0` 两个目录的创建时间，因此包内只有
   `x86_64-ot_kvm_x86_64_4_asic-r0` 一个 ot 目录。

4. 为何没重打：`r0`/`6_asic` 这两个目录是 **git 未跟踪文件**。`sonic-device-data`
   的依赖检测走 git 体系（`GIT_CONTENT_SHA` 缓存模式 + `git ls-files` /
   `git status -s` / `git hash-object`），未跟踪的新目录不被判定为"内容变化"，
   于是 deb 被当作未变而直接复用旧的。

## 修复内容

1. 把未跟踪的设备目录纳入 git，让依赖检测能感知后续变化：

   ```sh
   git add device/virtual-ot/x86_64-ot_kvm_x86_64-r0 \
           device/virtual-ot/x86_64-ot_kvm_x86_64_6_asic-r0
   ```

2. 强制重打 `sonic-device-data` 并重建镜像（增量，其它 deb/镜像/docker 均复用缓存）：

   ```sh
   make target/debs/bookworm/sonic-device-data_1.0-1_all.deb-clean
   make target/sonic-ot-vs.img.gz-clean
   make SONIC_BUILD_JOBS=8 target/sonic-ot-vs.img.gz
   ```

## 验证结果

```sh
dpkg-deb -c target/debs/bookworm/sonic-device-data_1.0-1_all.deb | grep ot_kvm
ls -d fsroot-ot-vs/usr/share/sonic/device/x86_64-ot_kvm_x86_64*-r0
```

应能看到 `x86_64-ot_kvm_x86_64-r0`、`x86_64-ot_kvm_x86_64_4_asic-r0`、
`x86_64-ot_kvm_x86_64_6_asic-r0` 三个目录；重新导出的镜像里
`show platform summary` 不再抛 `failed to locate platform directory`。

> 附注：ot-vs 虚拟平台的设备目录里没有 `platform.json` / 完整 hwsku 数据，
> 所以 `show platform summary` 仍可能只显示精简信息；要完整平台信息需平台侧补
> `platform.json` 等文件。


---

# 错误十二：WSL 构建无输出，实际在等待网络

## 与已有记录的对比

错误三、四、七记录了明确的 HTTP 403/404。本节补充网络超时与静默下载，不应把无输出都当作死锁或旧软件源失效。

## 现象与处理

2026-10-13 实测：WSL eth0 MTU 为 1380，Docker 默认桥接网络为 1500。部分 URL 的 HEAD 返回 200，但容器 GET 正文超时；同一资源在 host 网络和 MTU 1380 的专用网络中可以下载。

已创建专用网络 `sonic-build-wsl`，没有修改全局 Docker 网络。其他机器需先检查实际 MTU，已存在的网络不要重复创建：

```sh
ip -o link show eth0
docker network inspect sonic-build-wsl
# 仅在网络不存在且确认 MTU 为 1380 时执行：
docker network create --driver bridge \
  --opt com.docker.network.driver.mtu=1380 sonic-build-wsl
```

本机 `rules/config.user` 已配置：

```make
SONIC_VERSION_CACHE_SOURCE = $(abspath target/vcache)
DOCKER_BUILD_NETWORK = sonic-build-wsl
SONIC_BUILDER_EXTRA_CMDLINE += --network=sonic-build-wsl
DOCKER_EXTRA_OPTS = --mtu=1380
SONIC_CONFIG_MAKE_JOBS = 4
```

`Makefile.work` 的 slave base/user 构建命令增加可选参数 `$(if $(DOCKER_BUILD_NETWORK),--network $(DOCKER_BUILD_NETWORK))`。构建容器和容器内 Docker 分别使用上述网络参数及 MTU 参数。缓存改到仓库内 `target/vcache`，也补充解决错误七提到的 `/vcache` 权限问题。

2026-10-14 09:13 左右，构建停留在 `src/sonic-build-hooks/Makefile` 的 `wget -q`，下载 `https://packages.trafficmanager.net/debian/public_key.gpg`。独立请求该地址和微软公钥地址也超时；`-q` 隐藏进度，因此 CMD 没有输出。此次现象不足以证明与前一天 MTU 问题同因。

09:24 复查时已进入 `docker-config-engine-bullseye`，日志持续更新、容器有 CPU 活动；该次检查没有修改网络配置，不能记为实施了新的网络修复。

## 排查方法

```sh
ps -eo pid,ppid,stat,etimes,pcpu,args | grep -E 'make |wget |curl |cc1'
docker ps
docker stats --no-stream
find target -maxdepth 3 -type f -name '*.log' -printf '%T@ %p\n' | sort -nr | head
curl -fL --connect-timeout 10 --max-time 30 -o /dev/null \
  https://packages.trafficmanager.net/debian/public_key.gpg
```

确认等待下载时检查 WSL 网络/代理；编译进程和日志仍在推进则继续等待。不要并行启动多个构建来测试同一工作区。

---

# 错误十三：OpenSSH 9.2p1-2+deb12u5 源码下载 404

## 错误现象与根因

```text
[ FAIL LOG START ] [ target/debs/bookworm/openssh-server_9.2p1-2+deb12u5_amd64.deb ]
[ REASON ] : ... does not exist NON-EXISTENT PREREQUISITES: ...libnl-3-dev... ...libnl-route-3-dev...
dget https://security.debian.org/pool/updates/main/o/openssh/openssh_9.2p1-2+deb12u5.dsc
curl: (22) The requested URL returned error: 404
```

真正失败点是源码下载，不是缺少 libnl。两个开发包的安装日志均显示成功配置。`[ REASON ]` 和 `NON-EXISTENT PREREQUISITES` 是触发构建的说明，应继续阅读实际失败命令。本问题也不同于错误七的 sonicstorage 403。

## 修复内容

`src/openssh/Makefile` 保留版本和 SONiC 补丁，改用固定历史快照：

```diff
- dget https://security.debian.org/pool/updates/main/o/openssh/openssh_$(OPENSSH_VERSION_FULL).dsc
+ dget https://snapshot.debian.org/archive/debian/20251001T000000Z/pool/main/o/openssh/openssh_$(OPENSSH_VERSION_FULL).dsc
```

升级版本时需重新确认快照中包含所需版本。

## 验证结果

- 下载成功，`.dsc` 引用的源码、签名、Debian 补丁包共三份文件均通过 SHA-256 校验。
- 单独重试曾在测试阶段以 137 退出，原因未确认，未据此认定打包成功。
- 后续正式构建日志确认 **2026-10-14 10:27:31（北京时间）完成**，对应 OpenSSH `.deb` 已存在。
- 证据：`target/debs/bookworm/openssh-server_9.2p1-2+deb12u5_amd64.deb.log`。原始失败日志保存在 `target/build-logs/openssh-404-original.log`。


---

# 错误十四：libsnmp-dev 与 libnetsnmptrapd40 严格版本依赖冲突

## 错误现象

```text
dpkg: warning: downgrading libsnmp-dev from 5.9.3+dfsg-2+deb12u1 to 5.9.3+dfsg-2
libsnmp-dev depends on libnetsnmptrapd40 (= 5.9.3+dfsg-2); however:
 Version of libnetsnmptrapd40:amd64 on system is 5.9.3+dfsg-2+deb12u1.
dpkg: dependency problems prevent configuration of libsnmp-dev
```

该错误使 `libsnmp-dev_5.9.3+dfsg-2_amd64.deb-install` 失败，阻止依赖它的组件构建。

## 根因及与已有记录的区别

错误六发生在基础镜像 APT 软件源解析阶段；本问题发生在 SONiC 用 dpkg 安装自行编译的软件包时，不能靠调整 Bullseye 软件源解决。

Net-SNMP 5.9 将 trap 库拆为 `libnetsnmptrapd40`，`libsnmp-dev` 要求它与自身版本完全一致。旧规则没有将 trap 库收集到 `target/debs/<发行版>/`，也没有声明开发包对它的依赖，因此容器保留了预装新版库，SONiC 却安装了指定旧版开发包。

在 WSL 宿主机执行 `apt install libsnmp-dev` 无效；不要用 `--force-depends` 隐藏冲突。

## 永久修复

`src/snmpd/Makefile` 的 5.9 分支 `DERIVED_TARGETS` 增加：

```make
libnetsnmptrapd40_$(SNMPD_VERSION_FULL)_$(CONFIGURED_ARCH).deb
```

`rules/snmpd.mk` 在 `LIBSNMP_DEV` 定义前增加：

```make
ifneq (,$(filter bookworm bullseye,$(BLDENV)))
LIBNETSNMPTRAPD = libnetsnmptrapd40_$(SNMPD_VERSION_FULL)_$(CONFIGURED_ARCH).deb
$(LIBNETSNMPTRAPD)_DEPENDS += $(LIBSNMP)
$(LIBNETSNMPTRAPD)_RDEPENDS += $(LIBSNMP)
$(eval $(call add_derived_package,$(LIBSNMP_BASE),$(LIBNETSNMPTRAPD)))
$(SNMPTRAPD)_DEPENDS += $(LIBNETSNMPTRAPD)
$(SNMPTRAPD)_RDEPENDS += $(LIBNETSNMPTRAPD)
endif
```

并修改开发包依赖：

```make
$(LIBSNMP_DEV)_DEPENDS += $(LIBSNMP) $(LIBNETSNMPTRAPD)
```

适用于 Bookworm/Bullseye 的 5.9 系列，Buster 的 5.7 分支不引入 trap40 包。

## 验证结果

- Bookworm 中 `libsnmp-base`、`libsnmp40`、`libnetsnmptrapd40`、`libsnmp-dev` 均为 `5.9.3+dfsg-2`，状态均为 `ii`，修复时 `dpkg --audit` 无异常。
- Bookworm、Bullseye、Buster 三套 Make 依赖变量检查通过。
- 后续正式构建在 **2026-10-14 11:08:50 / 11:08:52（北京时间）** 分别完成 Bookworm trap 库和开发包安装。
- 日志：`target/build-logs/snmp-dependency-repair.log` 及 `target/debs/bookworm/` 下对应的 `deb-install.log`。

---

# 错误十五：新增派生包规则后，Bullseye 增量构建仍找不到 libnetsnmptrapd40

## 错误现象

```text
[ FAIL LOG START ] [ target/debs/bullseye/libnetsnmptrapd40_5.9+dfsg-4+deb11u1_amd64.deb-install ]
target/debs/bullseye/libnetsnmptrapd40_5.9+dfsg-4+deb11u1_amd64.deb does not exist
```

## 根因

这是错误十四修复后暴露的旧产物迁移问题。首次只补齐了 Bookworm 现存产物，遗漏了 Bullseye。Bullseye 的库已生成在 `src/snmpd/`，但增量构建复用了旧主包，没有重新执行产物收集。

`slave.mk` 的通用派生包规则依赖主包，主要更新现存文件时间戳，不会主动从源码目录找回缺失文件。仅声明新依赖，不保证已经构建过的目录立即补齐。它与错误十一的旧产物复用现象类似，但缺失对象是派生 `.deb`，不是设备目录的 Git 跟踪。

## 本机修复

在 WSL 的 `/home/xiao_zhen/sonic-kvm/sonic-buildimage` 下执行，先核对包名、版本、架构：

```sh
dpkg-deb -f src/snmpd/libnetsnmptrapd40_5.9+dfsg-4+deb11u1_amd64.deb \
  Package Version Architecture Depends
cp -p src/snmpd/libnetsnmptrapd40_5.9+dfsg-4+deb11u1_amd64.deb \
  target/debs/bullseye/
sha256sum src/snmpd/libnetsnmptrapd40_5.9+dfsg-4+deb11u1_amd64.deb \
  target/debs/bullseye/libnetsnmptrapd40_5.9+dfsg-4+deb11u1_amd64.deb
```

Bookworm 的旧目录若也缺文件，同理核对并收集 `5.9.3+dfsg-2` 版本，不得混用两个发行版的包。若源码目录没有匹配包，应通过修复后的规则重建该发行版 Net-SNMP 主包，不要创建空文件或只 touch 冒充产物。

确认当前 make 已退出后，原命令增量重试即可，本机无需全量 clean：

```sh
make SONIC_BUILD_JOBS=8 target/sonic-ot-vs.img.gz
```

## 验证结果

- 补齐前后 SHA-256 一致：`15f48147000625a4214602a55db27a77242432a3bcaa2de713404b0794398cde`。
- 当时单独安装验证被取消，最初只确认了文件补齐。
- 后续正式构建日志已确认：**2026-10-14 10:49:39 / 10:49:40（北京时间）**，Bullseye 的 trap 库和开发包均成功配置。


---

# 错误十六：SWSS mock tests 因 Too many open files 失败（已配置临时跳过测试）

## 2026-10-14 检查结果

13:38 的 `target/debs/bookworm/swss_1.0.0_amd64.deb.log` 显示测试失败，目标 `.deb` 未生成。并行内核任务仍在编译，因此 CMD 持续输出不能证明整轮构建正常。

`src/sonic-swss/tests/mock_tests/test-suite.log` 显示 6 个测试程序中 5 个通过、1 个失败。失败程序 `tests` 在以下用例的 SetUp 阶段异常退出：

```text
[ RUN      ] MuxRollbackTest.StandbyToActiveNeighborAlreadyExists
unknown file: Failure
C++ exception with description ":- readTextFile: failed to read file:
'/usr/share/swss/producer_state_table_apply_view.lua': Too many open files"
thrown in SetUp().
FAIL tests (exit status: 139)
```

打包结果：

```text
dh_auto_test: error: make -j4 check ... returned exit code 2
dpkg-buildpackage: error: debian/rules build subprocess returned exit status 2
```

## 已确认事实与待验证事项

当前构建容器的 nofile 软限制为 **1024**，硬限制为 **1048576**。报错是文件描述符耗尽，不应按 Lua 文件不存在处理。尚未确认是测试累计占用超过默认上限，还是存在描述符泄漏。

下一步应提高软限制后单独复跑失败测试程序，必要时检查 FD 数量和清理逻辑；测试通过后再确认 SWSS 打包成功。可评估为构建容器添加 `--ulimit nofile=65536:65536`，但这是待验证方案，本次检查没有应用，也没有跳过测试。

证据：`target/debs/bookworm/swss_1.0.0_amd64.deb.log`、`src/sonic-swss/tests/mock_tests/test-suite.log`。当前磁盘可用约 807 GiB，内存 available 约 13 GiB，未见磁盘或内存耗尽证据。


## 2026-10-14 后续处理：按用户要求跳过 SWSS 单元测试

本分支未使用 `BUILD_SKIP_TEST`，所以 `make BUILD_SKIP_TEST=y ...` 不生效；检查实际 SWSS 打包进程时 `DEB_BUILD_OPTIONS` 仍为空。本机在 `rules/config.user` 增加以下配置：

```make
# 仅跳过 SWSS 的测试，保留其他组件的默认行为。
swss_1.0.0_$(CONFIGURED_ARCH).deb_DEB_BUILD_OPTIONS += nocheck
```

`slave.mk` 在调用 dpkg-buildpackage 时读取包级 `_DEB_BUILD_OPTIONS`，该配置实际传入 `DEB_BUILD_OPTIONS=nocheck`。Make 变量展开已确认 SWSS 为 nocheck，而全局选项为空。`rules/config.user` 是本机配置，默认被 Git 忽略，迁移工作区时需一并保留。

已经运行的 make 不会自动重读配置。本次 SWSS 已测试失败，独立重试复用现存编译结果，使用 `dpkg-buildpackage --no-pre-clean` 并显式传入 nocheck；未中断内核编译。测试失败日志另存于 `target/build-logs/swss-tests-failed-20261014.log` 和 `target/build-logs/swss-test-suite-failed-20261014.log`。重试日志为 `target/build-logs/swss-nocheck-retry.log`，退出码保存在同名前缀的 `.result` 文件。

实际验证：2026-10-14 15:01 左右重试退出码为 **0**，已生成 `target/debs/bookworm/swss_1.0.0_amd64.deb`（约 3.1 MiB）及 `swss-dbg_1.0.0_amd64.deb`（约 110 MiB）。完整镜像仍需继续构建。

本措施绕过测试门槛，不表示 `Too many open files` 的根因已修复，也不表示测试通过。恢复测试时删除此配置；若已有跳过测试生成的 SWSS 包，需要对 SWSS 做针对性重建，确保测试实际执行。

---

# 2026-10-13 落地修复的补充说明

以下补充原有章节的实施情况，不替代最终镜像验证：

- **错误一**：本机检查时 `j2cli 0.3.12b0 / Jinja2 3.1.6` 已可运行，`make init` 成功，未额外安装旧版 imp shim。
- **错误三的失败传播**：`Makefile.work` 的 slave base 构建管道已增加 `set -o pipefail`，准备、构建、版本收集改用 `&&` 串联；已用失败桩确认 Docker 构建失败不会被 tee 吞掉。Buster 当时已有可用的 `mirrors.aliyun.com/golang` 地址，保留并成功下载；其他仍使用旧 Go 域名的位置改为 `dl.google.com/go`。
- **错误九至十一的验收**：发现 `scripts/build_kvm_image.sh` 在输出 `Installing SONiC` 后直接 `exit 0`，已移除提前成功退出，并补齐 QEMU 退出清理。`check_install.py` 已检查客体命令退出码和 traceback，不能以脚本退出 0 代替真实安装成功；`build_image.sh` 单 ASIC 参数缺省值改为 1。这些变更完成了局部验证，当前工作区最终单/4/6 ASIC 镜像构建及启动仍未全部验证完成。

---

# 2026-10-16：Ubuntu 24.04 四 ASIC 运行时修复

工作目录：`/home/xiao_zhen/sonic-kvm/sonic-buildimage-ubuntu2404`。

原 `target/sonic-4asic-ot-vs.img` 的 `/etc/os-release` 已是 Ubuntu 24.04.5 LTS，并非残留的 Debian 用户空间镜像；它在启动时发生 generator 段错误，因此文件存在不代表运行验证通过。保留的 6.1.0-22-2-amd64 内核带 Debian 构建标识，与 01 文档保留 SONiC 内核、迁移宿主用户空间的范围一致。

本次定位并修复的问题：

- `systemd-sonic-generator` 修改只读 vendor unit 目录，临时文件打开失败后未检查空指针。改为在 systemd 提供的 generator 输出目录生成完整 unit，并检查文件操作失败。只读目录复现及 14 项单元测试通过。
- `featured` 对 generated unit 执行 enable/disable 被 systemd 拒绝。此类 unit 改用 start/stop、mask/unmask 控制；33 项测试通过。
- OTN 初始化生成空的 ASIC 配置，且 `$(cfg_file_json_list)` 写法被当作命令执行；通用 reload 失败后各 ASIC 的初始化标志仍为 0。改为逐命名空间加载配置，并在成功后设置 `CONFIG_DB_INITIALIZED=1`；4 项回归测试通过。
- Ethernet SWSS 与 OTN OTSS 同时访问 ASIC_DB，导致 SAI/OTAI 消息冲突。OT-VS 镜像排除 Ethernet SWSS。
- 光板卡类型配置等待不存在的 OTAI 属性确认。改为保存类型元数据，并在拔卡清库后恢复 FEATURE 策略及虚拟 ASIC 身份信息；补充拔卡策略回归测试。
- 虚拟 OTN ASIC 缺少 `sub_role`，导致 `caclmgrd` 自动重启。空槽位初始化和板卡模板补齐 FrontEnd 角色，拔卡期间也保留该角色。
- `ifupdown2` 调用 Python 3.12 已删除的 `ConfigParser.readfp()`，导致 networking 表面成功但管理口未配置。新增可重建的软件包补丁，改用 `read_file()`。
- Ubuntu rsyslog 的 AppArmor profile 拒绝执行 `/usr/bin/rsyslog_plugin`。增加仅针对该插件的 `ix` 规则，继续继承原有限制，不关闭 AppArmor。
- 修正 OTSS/syncd-ot 进程监听器名称及 omprog 模块配置；虚拟平台缺少硬件 API 时，healthd 不再因未初始化变量异常并无限重启。

安装验收已改为同时检查数据库 JSON、Redis PING 和 CONFIG_DB_INITIALIZED，而非登录后固定等待 5 秒。

增量打包注意：不得直接用 `dpkg-deb -x` 将含 `/sbin`、`/lib` 目录的 Debian 包解到 Ubuntu merged-/usr 根文件系统，否则可能覆盖目录链接。本次失败的布局已保留供诊断，构建工具改为临时目录解包后仅更新需要的文件，并增加 `/sbin`、`/lib` 链接及 init 可执行性预检。

业务容器沿用 01 方案保留的原有基座，本次仅对 OTSS/syncd-ot 的配置层进行重建。最终宿主版本为 fix5，容器列表中仍可能出现 fix3 标签，这是复用同一份已修复容器内容，不是宿主用户空间回退。

最终 fix5 镜像验收结果（2026-10-16）：**通过本次数据库、插卡和管理网络验收**。

- 版本：`ubuntu-24.04-otn.0-39cd58296-4asicfix5`；宿主 Ubuntu 24.04.5 LTS，内核 6.1.0-22-2-amd64，ASIC Count 为 4。
- 主 Redis 与 redis0～redis3 的配置文件、PING、CONFIG_DB_INITIALIZED=1 全部通过。
- 全新 GNS3 节点冷启动及 systemd daemon-reload 均无 generator SEGV。
- 4 张 E110C 均为 Ready/ACTIVE，每个 ASIC 创建 44 个 OTAI 对象。关键进程分三次采样、间隔 30 秒，没有 PID 变化；拔插恢复后重复检查也通过。这是短时稳定性验证，不是长期压力测试。
- 1 号槽位配置 NONE 后，OTAI 板卡对象消失；空槽位时重启 caclmgrd 正常；重新配置 E110C 后恢复。ACL 服务自动重启计数为 0。
- 管理口通过 DHCP 获得 `192.168.122.155/24`，访问 NAT 网关 `192.168.122.1` 丢包率为 0%。DHCP 地址可能随环境变化。
- rsyslog_plugin 正常运行，保持 AppArmor 原有约束。
- 六个关键运行文件的 SHA256 与镜像 rootfs 中对应文件一致，最终 GNS3 客体未追加临时源码修补。

交付文件（以下均相对于上述工作目录）：

- `target/sonic-4asic-ot-vs.img`：标准文件名，已更新为最终 fix5。
- `target/sonic-4asic-ot-vs-ubuntu2404-4asicfix5.img`：同内容的版本化文件。
- 两份镜像的 SHA256：`1a0ad8d7144c2bf64e7daf6d303023ba7e5e659e02f12371294836ff29ef3f5b`。
- `target/SONiC-Ubuntu2404-4ASIC.gns3a`：GNS3 导入模板，8 GiB RAM、2 vCPU、10 个 e1000 接口、virtio 磁盘。
- `target/sonic-4asic-ubuntu2404-validation.json`：版本、校验值、验证范围和限制清单。
- `logs/39-build-4asicfix5-layout-fixed.log`、`logs/40-gns3-final-runtime-validation.log`、`logs/41-final-runtime-evidence.log`：最终安装、GNS3 功能和运行文件证据。
- 原故障镜像备份：`logs/pre-generator-fix/sonic-4asic-ot-vs.img`；上一轮 fix4 备份：`logs/pre-network-fix/sonic-4asic-ot-vs.img`。target 中其余带 generatorfix/fix3/fix4 的文件是中间版本。

GNS3 项目为 `sonic-ubuntu-4asic-validation`，节点为 `SONiC-Ubuntu-4ASIC`，控制台端口 5003。原单 ASIC 项目和节点没有修改。测试节点当前已插入 4 张板卡；新节点应等待服务就绪后使用 `sudo config slot 1 type E110C`（槽位号 1～4），`show slot 1 info` 查看，`sudo config slot 1 type NONE` 模拟拔卡。

验收边界：虚拟平台没有 `sonic_platform` 硬件 API，`watchdog-control.service` 仍显示失败，system-health 明确报告不支持并正常退出。插卡初始化瞬间仍可见 null OTAI OID 日志，随后对象创建与状态/进程检查通过。本次没有验证其他板型、真实光学指标、端到端业务转发或长期压力，不能据此宣称所有业务和实体硬件功能完整。

---

# 2026-10-16：四 ASIC 修复源码持久化与全新构建路径审计

检查结论：此前主要运行修复已经进入源码，但还存在三处持久化缺口，本次已补齐：

1. Noble 只导入业务容器，修改 Dockerfile 并不能修复重新复制进来的旧归档。正式 `sonic_debian_extension.j2` 现在在 load 后、版本 tag 前调用 `overlay-container-config.py`，对普通/debug OTSS 与 syncd-ot 镜像自动生成当前配置层。
2. `featured` 和槽位修复只存在子模块工作区，原 `sonic-utilities.patch` 只有发行版显示修复。现在完整保存 utilities/host-services 补丁（含 generated-unit 测试），并由 `make-noble` 自动检查/恢复；不会覆盖冲突文件。
3. merged-/usr 等检查此前只在 fix5 增量脚本中。现在 `build_debian.sh` 最终压缩前强制运行 `verify-runtime-rootfs.py`：核对关键安装文件与源码、Ubuntu 身份、目录链接、init 和 ifquery，并通过 `verify-generator.py` 在独立临时根目录中运行真正安装的 generator，以非特权身份禁止 vendor 写入，检查四 ASIC 和重复执行。旧产物不符合要求时停止构建。对应新工具、补丁和容器配置也加入 installer 的 Make 依赖。

原有修复的正式构建链已核实：generator 经其 deb 规则编译安装；featured、slot、healthd 分别经对应 wheel；config-setup 与 rsyslog AppArmor 覆盖经镜像模板；板卡模板经 sonic-device-data；ifupdown2 新补丁在 patch/series 中，由原始源码构建时应用；Ethernet SWSS 在 OT-VS 普通/debug 镜像装配列表中排除；数据库等待在标准 check_install.py 中执行。

本次实际验证：

- 独立临时目录重新编译 generator，没有复用旧目标文件：14 项测试通过。
- 两个干净子模块从 HEAD 恢复补丁、重复应用、冲突保护及导入模板检查：6 项通过。
- OTN 初始化 4 项、拔卡策略 1 项、healthd 2 项、featured 33 项通过。
- 从原始 ifupdown2 tarball 顺序应用全部 4 个补丁成功，确认 read_file 修复进入新源码。
- 实际用修复前的两个业务容器构建配置层，检查输出文件与源码完全一致，并确认原业务层、入口、环境、标签保持不变。
- 当前完整 rootfs 通过新打包检查；反向替换为修复前 generator 时，检查捕获其段错误（退出 -11），拒绝通过。
- 33 个父仓库文件已导出补丁，并在干净 HEAD 文件集合中完成 git apply --check、实际应用和逐文件内容比对。

证据：`logs/43-clean-runtime-source-tests.log`、`44-imported-container-overlay-tests.log`、`45-generator-artifact-negative-control.log`、`46-build-wiring-tests.log`、`47-featured-source-tests.log`、`48-runtime-patch-restore-test.log`。最初宿主测试因缺少 jq 失败，后在正式 Noble builder 中完整通过；最初隔离复制的 generator 测试夹具因相对符号链接失效，改为复制真实夹具后全部通过。

恢复补丁：`D:\sonic-kvm-doc\ubuntu2404-4asic-runtime-source.patch`。基线为 Ubuntu 移植仓库 `39cd58296d007abe0f26f429806249ee3f94edc2`。它携带本轮运行修复与构建检查，不是全部 Ubuntu 移植工作的备份；还需保留原有其他移植修改和输入。01 文档已增加第 8.3 节，说明恢复、正式构建与缓存处理。

边界：本次完成源码/构建链核查、独立组件重编译与回归验证，没有删除全部产物后再进行一次完整镜像构建，也没有重新进行新镜像 GNS3 验收；当前已验证 fix5 镜像和运行节点未替换。修改仍在本地工作区，未创建 Git 提交；新脚本和补丁必须随源码一起保存，不能只保存父仓库已有跟踪文件。正式构建的新增检查可防止已知缺陷静默进入镜像，不承诺未来上游、软件源或其他未覆盖功能永远无错误。
---

# 2026-10-16：结合 02 重写 01 的复现流程

01 已从早期手工移植稿改为固定提交、源码覆盖包、输入校验、正常构建和新节点验收流程。02 顶部补充历史结论勘误，保留原问题记录。

新发现：`platform/ot-vs/kvm-image.mk` 是独立于 one-image.mk 的镜像装配配方，之前未排除 Ethernet SWSS。本次同步普通/debug 过滤规则，并增加实际 Make 展开测试，两种配方和两种构建类型都保留 optical/database、排除 Ethernet。当前已验证镜像和 GNS3 节点未改变。

`D:\sonic-kvm-doc\01_assets` 保存 103 个源码/配置文件及内容/权限校验、53 个父仓库与递归子模块身份、26 项大型输入的校验值，以及恢复/输入复制工具。它补全旧运行补丁未包含的其他子模块修改；旧 `ubuntu2404-4asic-runtime-source.patch` 不作为本版完整复现入口。大型输入本体和完整 Git 对象不在附件内，须另行归档。

验证完成：02 引用的 53 个提交均属于固定基线的祖先；源码覆盖在干净基线 fixture 中预检、恢复、重复恢复、逐文件内容和执行权限比较、冲突拒绝均通过；26 项输入已实际复制到空目录并独立 SHA256 校验；15 段文档 Bash 命令和两个 Python 附件通过语法检查；7 项构建门禁/配方测试通过。证据位于 logs/50～54，并复制到 01_assets/verification。

限制：本轮没有执行完整镜像全量重建和新镜像的 GNS3 验收；在线 APT/pip/Cargo/Go、ubuntu:24.04 标签仍有漂移，附件不构成位级或离线可重复构建承诺。01 明确列出了原有测试跳过、可选功能容错和仿真范围。