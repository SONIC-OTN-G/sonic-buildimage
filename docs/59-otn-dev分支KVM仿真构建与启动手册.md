# 59-otn-dev 分支 KVM 仿真构建与启动手册

## §1 适用范围与前提

| 项 | 值 |
|:--|:--|
| 仓库目录 | `~/sb-otn-dev`（sonic-buildimage） |
| 分支 | `otn-dev-tom`（基底 = SONIC-OTN-G 的 `otn-dev`，本地多 1 个提交；用纯 `otn-dev` 构建流程相同） |
| 平台 | `otn-kvm`（KVM 仿真包，不是 ONIE 真机包） |
| 系统基线 | Debian 13（trixie）、kernel 6.12.41 |
| 与 tom-wsl 线的区别 | tom-wsl/ot-vs 线走 bullseye+bookworm、**没有** sonic-yanggen；本分支走 trixie、**自带** sonic-yanggen，开机自动生成 OTN CLI |

构建前逐条检查：

| 检查项 | 命令 | 期望 |
|:--|:--|:--|
| Docker 可用 | `docker info --format '{{.ServerVersion}}'` | 有版本号（实测 29.8.1） |
| 嵌套 KVM | `ls -l /dev/kvm` | 设备存在（镜像组装最后一步要起安装虚拟机） |
| 内存 | `free -g` | **构建峰值约需 10G**，见 §4.1 |
| 磁盘 | `df -h /` | 余量 ≥150G（`target/` 产物很占空间） |
| 子模块 | `git submodule status \| grep -c "^-"` | `0`（52 个子模块全部已初始化） |
| 端口 | `ss -tln \| grep -E ':222[0-9]'` | 启动仿真前确认目标端口空闲 |

## §2 构建仿真包（三条命令）

### 2.1 初始化子模块（一次性）

```bash
cd ~/sb-otn-dev
make init
```

- 为什么：把所有子仓库对齐到本分支钉住的 commit；首次要下载数 GB。已对齐的树会秒过。
- 产物/交接：`src/`、`platform/` 下各子模块就位，§2.2 的前提。

### 2.2 选平台

```bash
make NOBOOKWORM=1 configure PLATFORM=otn-kvm
```

- 为什么带 `NOBOOKWORM=1`：本分支 Makefile 默认 `NOBOOKWORM=0`，bookworm 与 trixie 两轮都会跑；仿真包只需 trixie 一轮。分派依据见表。

| 变量 | 默认值 | 本手册传值 | 效果 |
|:--|:--|:--|:--|
| `NOJESSIE`/`NOSTRETCH`/`NOBUSTER`/`NOBULLSEYE` | 1 | 不传 | 跳过旧发行版轮次（默认已关） |
| `NOBOOKWORM` | 0 | **1** | 跳过 bookworm 轮 |
| `NOTRIXIE` | 0 | 不传 | trixie 轮开启——**真正的镜像目标只在 trixie 轮组装**（`Makefile:55-57`） |

- 为什么不带会出事：不带 `NOBOOKWORM=1` 时 bookworm 轮先跑一轮全量包，纯属浪费；且 trixie 仍是最终组装轮，两轮都编完才出镜像。
- 动作：生成平台入口 `platform/otn-kvm/rules.mk`（内含 sai/otn-libs/syncd-otn-kvm/platform-modules/sonic-yanggen/三种 image 共 7 件套）、容器内建 work 目录、写 `.platform`/`.arch`。
- 首次执行会重建 `sonic-slave-trixie` 镜像（拉 apt 包，15-30 分钟）；之后重复执行很轻。
- 验收：`cat .platform` 输出 `otn-kvm`。

### 2.3 编镜像（必须后台）

```bash
mkdir -p ~/build_logs
setsid nohup make NOBOOKWORM=1 target/sonic-otn-kvm.img.gz \
  > ~/build_logs/otn_build.log 2>&1 < /dev/null &
```

- 为什么后台：终端工具逾时会杀整棵进程树，前台长构建必死在中途；`setsid nohup` 让构建脱离终端会话。
- 为什么日志放 `~/build_logs`：`/tmp` 会被系统清理，实测日志被清空两次，排障时无从查起。

各阶段与耗时（首次；增量构建只跑缺失部分）：

| 阶段 | 内容 | 首次耗时 |
|:--|:--|:--|
| slave 镜像 | 重建 `sonic-slave-trixie` | 15-30 分钟 |
| 内核 | `linux-headers`/`linux-image` 6.12 编译 | **约 2 小时**（实测 1 小时 55 分，最大头） |
| deb 群 | 数百个 SONiC/三方 deb | 1-1.5 小时 |
| wheels | python wheel | 数十分钟 |
| docker 群 | 约 35 个 `docker-*.gz` | 约 1 小时 |
| image 组装 | 容器内起 10G 的 ONIE 安装虚拟机装盘 → squashfs → `.bin` → `.img.gz` | 20-30 分钟 |
| 合计 | | **3-5 小时** |

产物与验收：

| 产物 | 说明 |
|:--|:--|
| `target/sonic-otn-kvm.bin` | ONIE 安装器（真机用） |
| `target/sonic-otn-kvm.img.gz` | **KVM 磁盘镜像（仿真用）**，实测约 900MB，解压约 1.96GB |

```bash
ls -la target/sonic-otn-kvm.bin target/sonic-otn-kvm.img.gz
gzip -t target/sonic-otn-kvm.img.gz && echo 镜像完好   # 校验 gzip 完整性再拿去开机
```

- 进度查看：`grep -E "\[ building \]|\[ finished \]" ~/build_logs/otn_build.log | tail -3`。

## §3 启动仿真

### 3.1 解压磁盘

```bash
gunzip -c ~/sb-otn-dev/target/sonic-otn-kvm.img.gz > ~/otn-dev-sim.img
```

- 为什么：`.img.gz` 是压缩后的原始磁盘（ext4 + GRUB 引导），qemu 直接以它为 `-hda` 启动。
- 改代码后重建镜像时，重新解压一份新盘，避免旧盘残留配置干扰。

### 3.2 起 qemu（后台）

```bash
setsid nohup qemu-system-x86_64 -hda ~/otn-dev-sim.img \
  -enable-kvm -m 4096 -smp 4 -nographic \
  -netdev user,id=net0,hostfwd=tcp::2222-:22 \
  -device e1000,netdev=net0 \
  > ~/build_logs/otn_sim_console.log 2>&1 < /dev/null &
```

- `-enable-kvm`：KVM 加速，需 `/dev/kvm`（WSL2 已具备）。
- `hostfwd=tcp::2222-:22`：把宿主 2222 转到 VM 的 22 端口；**端口按机器实际情况选**，用前先 `ss -tln` 查占用（本机 2223 曾被其他仿真占用）。
- `-nographic`：串口控制台输出进日志文件，开机失败时看 `otn_sim_console.log`。
- 开机 2-4 分钟；GRUB 的 `efi_gop.mod not found` 警告无害。

### 3.3 登录

```bash
sshpass -p YourPaSsWoRd ssh -o StrictHostKeyChecking=no -p 2222 admin@localhost
```

- 默认账号 `admin`、密码 `YourPaSsWoRd`（换环境需相应修改）。
- 连接被重置（`Connection reset`）说明还在开机，等 1-2 分钟重试。

### 3.4 关机

```bash
# VM 内
sudo poweroff
# 或宿主强制
kill <qemu PID>
```

## §4 注意事项与已知坑

### 4.1 内存：构建最后一步要 10G

- 事实：`scripts/build_kvm_image.sh:7` 写死 `MEM=10240`，镜像组装的 ONIE 安装步骤会起一台 10G 的虚拟机。
- 处理：**构建前停掉所有仿真 VM**（4G 一台的就足以把余量吃穿）。若机器内存确实不足，可临时调小 `MEM`，构建完还原源文件；调小有安装超时风险。

### 4.2 坑表

| 症状 | 根因 | 处理 |
|:--|:--|:--|
| `couldn't find remote ref refs/tags/frr-*` / `not our ref <sha>` | frr 子模块的 pin 不在 sonic-net 镜像上 | 改 fetch 源到上游原仓：`git -C src/sonic-frr/frr remote set-url origin https://github.com/FRRouting/frr.git`（本树已改好，持久有效） |
| `slave.mk:1136: *** open: target/python-wheels/trixie/xxx.whl.log: No such file or directory` | trixie 的 wheel/deb 工作目录未创建 | `mkdir -p target/{python-wheels,python-debs,files,phony}/trixie` 后重跑 |
| wheel 产物是 `scapy-2.4.5`，但目标要 `scapy-2.6.1.dev0`，`mv` 找不到文件 | 旧构建残留的 `src/scapy/scapy/VERSION`（内容 2.4.5）压过 git describe 的版本 | 删除该残留文件 `rm src/scapy/scapy/VERSION` 后重跑 |
| `unable to delete tmp-sonic-slave-trixie ... container is using` | 旧容器仍引用临时镜像 | `docker rm -f <容器ID>` 后重跑 |
| 构建进程凭空消失、日志缺失 | 前台运行被终端逾时连坐；日志写在 `/tmp` 被清理 | 一律 `setsid nohup` 后台 + 日志放 `~/build_logs` |
| 组装阶段 OOM / kvm 起不来 | 10G 安装步骤 + 其他 VM 同跑 | 见 §4.1；构建期间不跑仿真 |
| 端口连不上 / 连接被重置 | 端口被其他 VM 占用，或 VM 未开机完成 | `ss -tln` 查占用换端口；开机等 2-4 分钟 |

### 4.3 增量构建语义

- 已构建的 deb/wheel/docker 会命中缓存，重跑只补缺——改代码后重建通常分钟级到数十分钟。
- 改动 `platform/otn-kvm/**` 或内核相关源码会触发大段重编，按首次耗时预估。
- 换了分支或平台（如切到 tom-wsl/ot-vs）必须重新 `make configure`，两套 `target/` 产物不可混用。

## §5 故障速查

| 先查什么 | 命令 | 判断 |
|:--|:--|:--|
| 构建是否在跑 | `pgrep -x make` | 无输出 = 已死，看日志尾部找错误 |
| 卡在哪一步 | `grep -E "\[ building \]|\[ finished \]" ~/build_logs/otn_build.log \| tail -3` | 定位失败阶段 |
| 失败包的真实报错 | `grep -iE "error|fatal" ~/build_logs/otn_build.log \| tail` | 对照 §4.2 |
| 磁盘满 | `df -h /` | 清理 `target/` 旧镜像或 docker 镜像 |
| VM 是否活着 | `pgrep -af qemu-system` + 看 `otn_sim_console.log` 尾部 | 无 qemu = 已退出，查日志 |

## §6 附录

| 关键路径/名称 | 位置 |
|:--|:--|
| 平台选择状态 | `.platform`（内容 `otn-kvm`）、`.arch` |
| 平台定义 | `platform/otn-kvm/`（rules/one-image/kvm-image/raw-image/syncd/sai/sonic-yanggen 等 7 件套） |
| 构建产物 | `target/sonic-otn-kvm.bin`、`target/sonic-otn-kvm.img.gz` |
| ONIE recovery ISO | `target/files/trixie/onie-recovery-x86_64-otn-kvm_x86_64-r0.iso`（35MB，构建自动下载） |
| yanggen 服务单元 | `/usr/lib/systemd/system/sonic-yanggen.service`（Type=oneshot，After=swss/syncd） |
| yanggen 运行日志 | `/var/log/sonic-yanggen.log`（VM 内） |
| 构建期 YANG 落点 | `/usr/share/sonic/device-yang/<平台>/`（VM 内） |
| 运行期生成插件 | `/usr/local/lib/python3.13/dist-packages/{show,config}/plugins/auto/`（VM 内） |

相关文档（只引用，不转述）：

- 构建命令入口与输出总览：`docs/03-構建系統/30-构建命令入口与输出总览.md`
- 仿真启动内部机制（容器拉起顺序等）：`docs/02-環境與仿真/13-仿真启动全流程.md`
- sonic-cli-gen 机制：`docs/06-數據採集/57-sonic-cli-gen-YANG模型轉CLI機制.md`
- sonic-cli 命令到 CONFIG_DB 全链：`docs/06-數據採集/58-sonic-cli命令配置到CONFIG_DB.md`
