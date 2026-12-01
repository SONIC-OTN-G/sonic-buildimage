# SONiC-OTN 本地 QEMU 仿真构建与测试手册

**目标环境**　x86-64 Linux 宿主机，Docker 构建，QEMU/KVM 运行，SONiC-OTN Bookworm 客体。本文以四 ASIC 平台为例，槽位 1 使用 P230C，槽位 2 使用 E110C。第 3 节给出镜像构建流程，第 4 节说明如何直接启动已有系统盘，第 5 节列出业务验收步骤。已有工作盘的实测结果见第 4 节末尾。

**源码范围**　本分支包含顶层构建源码、设备模板、下载源修复、子模块版本指针和四个构建补丁。首次构建需要联网获取子模块、Debian 软件包、容器基础层和 ONIE 恢复 ISO。已在该源码基线上验证四个补丁的首次应用与重复执行。本版尚未完成从干净环境全量编译到四 ASIC 冷启动的验收。已知失败点是构建期间客体执行 `show version` 时无法连接 Redis。下文给出验收判据和定位步骤。

## 1　准备构建机

使用支持硬件虚拟化的多核 x86-64 主机。构建目录和 Docker 数据目录合计至少预留 300 GB 可用空间；若位于不同分区，分别检查余量。构建脚本给安装虚拟机分配 8 GiB 内存，宿主还要同时运行 Docker 和编译进程，建议从 16 GiB 内存起步。WSL2 或其他虚拟机须向 Linux 暴露嵌套 KVM，源码应放在支持 Unix 权限和符号链接的 Linux 文件系统中。

以下为 Ubuntu 22.04、系统 Python 3.10 的准备示例。在 Bash 中运行。已有可用 Docker Engine 的主机可沿用现有安装，下面的 `docker.io` 适用于尚未安装 Docker 的主机。

```bash
sudo apt-get update
sudo apt-get install -y git make curl ca-certificates python3-venv qemu-system-x86 qemu-utils openssh-client gzip
sudo apt-get install -y docker.io
sudo systemctl enable --now docker
sudo usermod -aG docker,kvm "$USER"
```

重新登录使组权限生效。选择一个 Linux 工作目录，在其中创建工具环境。后续构建使用普通用户。j2cli 依赖旧版 Python 的 imp 模块，示例使用 Python 3.10。

```bash
python3 -m venv .qemu-build-tools
source .qemu-build-tools/bin/activate
python -m pip install 'j2cli==0.3.10' 'setuptools<81'
j2 --version
docker version
test "$(uname -m)" = x86_64 && test -r /dev/kvm && test -w /dev/kvm && echo 'KVM ready'
df -h .
docker info --format 'Docker data root: {{.DockerRootDir}}'
```

确认 j2 打印版本、Docker 同时显示 Client 和 Server、终端输出 `KVM ready`。使用 WSL 的 Docker 集成时，还应确认 Docker 所用 Linux 后端能把 KVM 设备传给构建容器。

## 2　从 GitHub 克隆构建源码

在第 1 节的工作目录中执行以下命令，克隆本仓库的 `qemu_otn_pre` 分支。迁移时采用的构建源码基线为 `160e8f92b0c797392afb76364e8a4ee61675cc9b`。子模块由第 3 节的构建入口统一初始化并应用补丁。

```bash
git clone --branch qemu_otn_pre --single-branch https://github.com/SONIC-OTN-G/sonic-buildimage.git
cd sonic-buildimage
```

### 此版本包含的下载源修复

| 下载环节 | 固定版本采用的处理 | 源码内的核对位置 |
|---|---|---|
| Debian 构建环境 | 按发行版生成源列表。Bullseye 默认使用 Debian 归档和 2025-01-13 安全快照；安全仓库的 suite 由模板按地址生成。Buster 使用旧版 security 布局。启用镜像快照模式时按该模式的规则生成。 | `scripts/build_mirror_config.sh`、`files/apt/sources.list.j2` |
| Go 和组件归档 | Go 压缩包使用替代下载入口；多项原 sonicstorage 依赖改用 packages.trafficmanager.net 的 public 路径，并保留锁文件中的内容校验值。 | `sonic-slave-bullseye/Dockerfile.j2`、`files/build/versions/default/versions-web`、`tools/buildfix/patches/` |
| OpenSSH 源码包 | 从 2025-10-01 Debian 快照获取与打包规则匹配的源码版本。 | `src/openssh/Makefile` |
| OT-VS 安装介质 | 分别声明单、四、六 ASIC 恢复 ISO，从 ot_kvm_onie 的 v1.0 发布下载，并作为 KVM 目标依赖。 | `platform/ot-vs/onie.mk`、`platform/ot-vs/kvm-image.mk` |

这些修复已进入代码。接收者无需手工批量替换 URL。上游服务和网络连通性仍会影响首次下载。

## 3　初始化、选平台、编译镜像

以下命令从刚检出的源码根目录运行。使用源码内的构建入口，使 VPP、BMP、Linux 内核和 REST API 的补丁应用到各自锁定的提交。示例为新检出目录写入项目内缓存设置，沿用默认 Docker 网络和软件包测试策略。

```bash
set -euo pipefail
mkdir -p target/vcache
printf '%s\n' 'SONIC_VERSION_CACHE_SOURCE = $(abspath target/vcache)' > rules/config.user
bash tools/buildfix/make init 2>&1 | tee init.log
bash tools/buildfix/make configure PLATFORM=ot-vs 2>&1 | tee configure.log
bash tools/buildfix/make SONIC_BUILD_JOBS=4 BUILD_MULTIASIC_KVM=y \
    target/sonic-ot-vs.img.gz 2>&1 | tee build.log
```

构建会生成 Debian 包和运行容器，封装 `target/sonic-ot-vs.bin` 安装器，再由 QEMU 挂载对应 ONIE ISO、安装介质和空 QCOW2 盘。安装完成后，脚本从系统盘再次引导，在客体中执行 `uptime`、`show version`、`show platform summary` 和 `sync`。每个规格通过客体检查后才压缩其系统盘。多 ASIC 开关开启时按单、四、六 ASIC 顺序生成。

**构建通过条件**　上述 make 返回 0，且以下三个压缩盘都存在并通过完整性检查。日志末尾的 make 错误、单独出现的安装器或未压缩工作盘均不能证明整个目标完成。

```bash
for disk in target/sonic-{ot-vs,4asic-ot-vs,6asic-ot-vs}.img.gz; do
    test -s "$disk"
    gzip -t "$disk"
    sha256sum "$disk"
done
```

## 4　启动四 ASIC 仿真机

在宿主机源码根目录运行。将压缩镜像解压为基盘；若只有安装完成的未压缩工作盘，可复制该盘作为基盘。将基盘设为只读，再创建可写覆盖盘；后续测试的变更都写入覆盖盘。以下准备命令使用新的实验目录，只执行一次。磁盘扩展名为 .img，构建脚本创建的实际格式为 QCOW2。

```bash
set -euo pipefail
mkdir qemu-lab
cd qemu-lab
if test -s ../target/sonic-4asic-ot-vs.img.gz; then
    gzip -dc ../target/sonic-4asic-ot-vs.img.gz > base.qcow2
else
    # 仅供验证已安装的工作盘；先确认构建进程已退出。
    cp --sparse=always ../target/sonic-4asic-ot-vs.img base.qcow2
fi
qemu-img info base.qcow2
qemu-img check -f qcow2 base.qcow2
chmod a-w base.qcow2
qemu-img create -f qcow2 -F qcow2 -b base.qcow2 test.qcow2
```

从实验目录启动 QEMU。系统已经安装在磁盘上，可直接引导。保持该终端打开，串口会显示启动过程；另开终端进行 SSH 登录。再次启动时只重复 QEMU 命令。

```bash
qemu-system-x86_64 -name sonic-ot-vs -accel kvm -cpu host -smp 1 -m 4096 \
    -machine smm=off -nographic -boot order=c \
    -drive file=test.qcow2,format=qcow2,if=virtio \
    -nic user,model=e1000,hostfwd=tcp:127.0.0.1:10022-:22
```

先在 QEMU 串口用实验账号 `admin` 登录，默认密码为 `YourPaSsWoRd`。在**客体**执行下一段。实测首次启动时 SSH 服务已运行，但管理接口 eth0 仍为 DOWN；端口转发要等客体取得地址后才能使用。

```bash
ip -br addr show eth0
# eth0 没有 IPv4 地址时执行
sudo dhclient -1 -v eth0
ip -br addr show eth0
```

QEMU 默认用户网络在本次测试中分配了 `10.0.2.15/24`。现在另开**宿主机**终端登录：

```bash
ssh -p 10022 admin@127.0.0.1
```

上述命令建立一台独立虚拟机，只连接用户模式管理网络。GNS3 项目中的连线和相邻节点由 GNS3 管理，多节点互通需在对应拓扑中另测。同一覆盖盘每次只由一个 QEMU 进程打开。


### 四 ASIC 工作盘实测结果

使用 QEMU 10.2.1、KVM、1 个虚拟 CPU 和 4096 MiB 内存测试。输入是已安装的四 ASIC 工作盘，SHA-256 为 `2fa1e75f983279903d8cf49556472cd324e5b1b44f01a76330638ae0f5bc381d`。客体报告 Debian 12.15、构建提交 `9ea9ac7c3`，版本带 `dirty` 标记。现场只有未压缩工作盘，本次覆盖了第 4 节的复制分支；第 2 节固定源码提交的全量重编与压缩产物仍待独立验证。

| 项目 | 本次结果 |
|---|---|
| 磁盘与启动 | QCOW2 检查无错误，容量 16 GiB；创建覆盖盘后，按本节 QEMU 参数直接启动，到达 SONiC 串口登录提示。 |
| 管理面 | 首次在串口执行 DHCP 后，SSH 登录成功。`show version` 和 `show platform summary` 成功，ASIC Count 为 4；全局和四个 ASIC 的 CONFIG_DB PING 全部返回 True。 |
| P230C，槽位 1 | 下发在本次 150 秒观测窗口内未完成；型号已写入，但线路状态查询返回 NA。检查时 otss0 中的 orchagent 和 syncd-ot0 中的 syncd 均已退出。线路业务验收未通过。 |
| E110C，槽位 2 | 板型下发成功，运行态为 ACTIVE，VOA、EDFA、OSC 均返回对象。第 5.3 节的 12 dB 写入返回退出码 1 和 `Don't support field voa_attenuation`；配置及运行态仍为 15.0 dB。 |
| 保存与冷启动 | `config save -y` 成功。关机后用同一覆盖盘重新启动，SSH、五个数据库和两个板型的配置读回成功。检查时两槽运行态为 NA，对应 syncd 容器中均缺少 `/tmp/linkup`；板卡自动恢复验收未通过。 |
| 撤销配置 | 在测试盘上将两槽型号设为 NONE，两个命令均返回 0，随后查询均显示原配置型号已清除。 |

## 5　从系统健康到业务配置的验收

以下命令均在 **SONiC 客体** 中运行。先检查数据库，再配置板卡，最后检查保存和冷启动。槽位从 1 编号，数据库命名空间从 0 编号，因此槽位 2 对应 asic1。

### 5.1　系统、容器与数据库

```bash
show version
show platform summary
systemctl --failed --no-pager
sudo docker ps -a --format 'table {{.Names}}\t{{.Status}}'
sudo sonic-db-cli CONFIG_DB PING
for i in 0 1 2 3; do
    echo "asic$i"
    sudo sonic-db-cli -n "asic$i" CONFIG_DB PING
done
```

通过条件为平台标识 `x86_64-ot_kvm_x86_64_4_asic-r0`、版本命令成功、全局及四个 ASIC 数据库均返回成功（本版本显示 `True`，其他客户端可能显示 `PONG`）。检查 `database`、`database0` 至 `database3`，以及对应编号的 `otss`、`syncd-ot` 容器是否稳定运行。若仍在启动，稍候复查；记录持续退出或重启的实例。

### 5.2　板卡配置和对象枚举

```bash
sudo config slot 1 type P230C
sudo config slot 2 type E110C
show slot 1 config
show slot 1 info
show slot 1 line 1 state
show slot 1 alarm current
show slot 2 info
show slot 2 voa all info
show slot 2 edfa all info
show slot 2 osc all info
```

等待两张板卡初始化完成。P230C 应显示正确型号、可读的线路侧状态和运行状态；E110C 应能枚举衰减器、放大器与光监控通道。检查对象名称中的槽位号，避免把另一个槽位的数据当作通过证据。告警命令能返回列表或空集即可检验查询入口；仿真告警数量和模拟光功率没有物理验收意义。

### 5.3　单对象写入、回读与恢复

此项用于检验当前镜像是否支持在线设置衰减值。若 CLI 报字段不支持，记录错误并核对原值，结束此项。写入成功后才执行恢复步骤。在槽位 2 的第一个 VOA 上测试衰减设置。先记录配置原值、状态原值和第二个 VOA 的值。下面用 12 dB 作示例；若原值已是 12，则改用该板型允许的另一个不同值。

```bash
show slot 2 voa 1 config
show slot 2 voa all info
sudo config slot 2 voa 1 att 12
show slot 2 voa 1 config
show slot 2 voa all info
sudo sonic-db-cli -n asic1 CONFIG_DB HGET 'ATTENUATOR|ATTENUATOR-1-2-1' attenuation
```

配置层应读到目标值。另行核对 `info` 中目标对象的运行态衰减，以及第二个 VOA 是否保持原值。若只有 CONFIG_DB 更新，记为“配置写入通过、运行态回读未通过”。恢复时把以下输入填为本次记录的配置原值，再复查两个对象。此项覆盖虚拟设备的软件链路，实际光衰减需在硬件上测量。

```bash
read -r -p '输入测试前记录的 VOA 1 衰减值（dB 数字）: ' original_db
sudo config slot 2 voa 1 att "$original_db"
show slot 2 voa 1 config
show slot 2 voa all info
```

### 5.4　保存、冷启动和退出

在客体执行 `sudo config save -y`，记录两槽的型号、对象名和恢复后的 VOA 值，随后执行 `sudo poweroff`。等待宿主机 QEMU 进程退出，用第 4 节同一条启动命令重开 **同一个 test.qcow2**。再次执行 5.1 的健康检查及 5.2、5.3 的只读查询。将配置是否保留、虚拟板卡是否自动就绪、运行态是否恢复分别记录。如果重启后必须重新下发板型才能恢复，应记为冷启动恢复失败。

如需测试撤销配置，在专用测试盘完成上述记录后执行 `sudo config slot 1 type NONE` 和 `sudo config slot 2 type NONE`，再用 `show slot 1 config`、`show slot 2 config` 确认原型号已撤销。撤销会清理对应槽位的数据。最后在客体正常关机。

## 6　常见中断及取证位置

| 现象 | 检查与处理 |
|---|---|
| init 提示缺少 j2，或出现 imp 模块错误 | 在同一终端重新激活第 1 节的虚拟环境，确认 `command -v j2` 与 `j2 --version`，再重试 init。 |
| init 无法下载子模块，或补丁报告 HEAD 不符 | 查看 init.log 中首个失败仓库，恢复网络后重跑 init；核对 `tools/buildfix/submodules.json` 的提交号。保留补丁检查，避免把子模块切到最新分支。 |
| APT、Go 或归档文件返回 403/404 | 从 build.log 找出第一个失败 URL、发行版和文件名。在相同构建网络内检查索引和具体文件；若只在 Docker 内失败，检查 Docker DNS、代理与 MTU。校验失败时应核对文件版本与来源。 |
| 安装阶段 QEMU 启动失败 | 检查宿主与 Docker 后端的 KVM 设备、可用内存，以及 ONIE ISO 是否对应本轮 ASIC 数。构建客体使用串口端口 9000，避免并行启动共享相同网络和端口的构建实例。 |
| 四 ASIC 阶段出现 Unable to connect to redis | 保留 build.log 和 `target/sonic-ot-vs.img.gz.log`（若已生成）。如留有已安装的四 ASIC 工作盘，待构建退出后在其副本上启动，执行 5.1。用 `sudo journalctl -b -u database -u database@0 --no-pager` 和 `sudo docker logs database0` 定位首个失败实例，其他编号按实际替换。记录它是延迟就绪还是持续退出；修复后重新走构建检查和冷启动验收。 |

建议在验收记录中保留源码提交号、系统盘 SHA-256、宿主与客体版本、四个数据库的响应、两种板型的状态、VOA 修改前后及恢复值，以及冷启动后的结果。这样其他人能对同一系统盘复核每个判据。
