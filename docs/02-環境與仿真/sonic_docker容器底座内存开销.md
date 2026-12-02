# sonic_docker 容器底座内存开销

## §1 背景与问题

要回答的问题是：在 `sb-otn-dev` 分支的 KVM 仿真 VM 上，Docker 容器底座（dockerd、containerd、containerd-shim）到底占多少内存？这些内存里，哪些是 Docker 自身，哪些是容器内业务进程？

本文记录两组场景：**S1 13 容器运行态**、**S2 0 容器冷底噪（M0-cold-deployed）**。`M0` 已经测得；每加一个容器的增量 `ΔM` 仍需空容器实验。场景定义见 §2，结论见 §5。

### §1.1 术语

| 术语 | 白话解释 |
|:--|:--|
| dockerd | Docker 守护进程；负责 API、镜像、网络、容器生命周期 |
| containerd | 底层容器管理引擎；真正负责拉起、停止容器 |
| containerd-shim | 每个容器一个的“监护人”；容器主进程之外，由它负责回收状态 |
| image | 只读容器模板；Docker 用它创建容器，本身不运行 |
| container | 用 image 创建的运行实例；0 容器时没有运行实例 |
| cgroup | Linux 的资源分组账本；每个容器一个 `docker-<id>.scope` |
| RSS | 常驻内存；把共享页在每个进程里重复计算 |
| USS | 进程私有内存（Unique Set Size）；不含共享页，相当于进程独占的部分 |
| PSS | 按比例分摊共享页后的常驻内存；PSS = USS +（共享内存 ÷ 共用进程数），更适合跨进程比较 |
| anon | 匿名内存；进程私有堆、栈等 |
| file | 文件页缓存；可回收，不等于真实压力 |
| kernel | 内核对象；socket、slab、page table 等 |

### §1.2 测量环境

| 项 | 值 |
|:--|:--|
| 仓库 / 分支 | `~/sb-otn-dev` / `otn-dev-tom`（基底 `otn-dev`） |
| VM | QEMU：S1 端口 2223（`vm-bw-test.img`）；S2 端口 2224（`m0-cold.qcow2`，backing `vm-otn-dev-tom.img`），4 GB，4 vCPU |
| SONiC 版本 | `SONiC.otn-dev-tom.0-448616afd` |
| 系统 | Debian 13.8，kernel `6.12.41+deb13-sonic-amd64` |
| 平台 / HwSKU | `x86_64-otn-kvm_x86_64-r0` / `OLS-V` |
| 容器数 | S1 **13**；S2 **0**（M0-cold-deployed） |
| 测量时间 | S1 VM 内 `2026-11-27 04:32 UTC`；S2 VM 内 `2026-12-02 04:03 UTC`；宿主机日期 `2026-12-02` |

### §1.3 cgroup 边界

Docker 自身和容器内业务进程不在同一个 cgroup，这是本次能把“底座”和“业务”分开的关键。

```text
/sys/fs/cgroup/system.slice
├── docker.service/                 → dockerd
├── containerd.service/             → containerd + containerd-shim × N（S1: 13，S2: 0）
└── docker-<id>.scope/ × N         → 容器内业务进程（S1: 13，S2: 0）
```

因此：

- 只读 `docker.service` 与 `containerd.service`，得到的是 **Docker 底座**。
- 读 `docker-<id>.scope`，得到的是 **某个容器的总量**，包含容器内所有进程。

## §2 测试场景

两组场景使用同一个 `otn-dev-tom.0-448616afd` 构建。

| 场景 | 容器数 | images | 用途 | 数据来源 |
|:--|--:|--:|:--|:--|
| S1：13 容器运行态 | 13 | 25 | 真实部署下的 Docker 底座快照 | 2223 VM，`vm-bw-test.img` |
| S2：0 容器冷底噪 | 0 | 25 | 固定底噪 `M0-cold-deployed` | 临时 VM，`vm-otn-dev-tom.img` overlay，端口 2224 |

### §2.1 S1：13 容器运行态

- VM：QEMU 端口 2223，4 GB，4 vCPU。
- 正常开机，`sonic.target` 自动拉起 13 个容器。
- 只读 `docker.service` + `containerd.service`，不读容器 scope。
- 量到的是运行时 Docker 底座，包含 13 个 shim、image/容器相关的 page cache。

### §2.2 S2：0 容器冷底噪（M0-cold-deployed）

做法是让 Docker 平台待命、但没有任何容器；images 保留，代表真实部署状态。

1. 用 `vm-otn-dev-tom.img` 做 qcow2 overlay，开临时 VM（端口 2224）。
2. 第一次正常开机后，mask 所有容器 service：
   `sonic.target`、`database`、`swss`、`syncd`、`pmon`、`teamd`、`bgp`、`lldp`、`snmp`、`gnmi`、`mgmt-framework`、`eventd`、`radv`、`sysmgr`。
3. `reboot`。
4. 重启后 `docker` / `containerd` 仍会起，但容器不会起；清掉第一次开机留下的 stopped containers：
   `docker rm -f $(docker ps -aq)`，images 保留。
5. `systemctl restart docker`，等 30–60 秒。
6. 确认 0 容器、0 shim、25 images，再只读两个 Docker cgroup。

| 项目 | S2 状态 |
|:--|:--|
| 容器数 | 0 |
| shim 数 | 0 |
| images | 25（`docker system df` 显示 1.343 GB） |
| `sonic.target` | inactive |
| `docker` / `containerd` | active |

说明：`docker images -q` 会列出 50 行，因为每个 image 有两个 tag（`:latest` 与 `:otn-dev-tom.0-448616afd`）；unique image 仍是 25 个。

## §3 测量方案

以下三种口径对 S1 / S2 都适用；S1 有 13 个 shim，S2 为 0。

### §3.1 RSS 口径

**做法**：用 `ps` 按进程名取 RSS，再把 dockerd、containerd、所有 shim 相加。

```text
ps -eo rss,comm
      │
      ├── dockerd      ─┐
      ├── containerd   ├─→ 直接相加（共享页重复计）
      └── shim × N     ─┘
```

**好处**：一条命令就能得到直观数字，适合快速排查。

**代价**：RSS 会把共享页在每个进程里各算一次。以 S1 为例，13 个 shim 的 RSS 每个约 16.0–16.6 MiB，合计约 210.6 MiB，但其中大部分是同一个 shim 二进制和共享库的页；真实增量远小于这个数。因此 RSS 不能直接作为“底座内存”的结论。

### §3.2 PSS 口径

**做法**：读每个进程的 `/proc/<pid>/smaps_rollup`，取 `Pss`、`Private_Dirty`、`Shared_Clean`，再对 dockerd、containerd、所有 shim 加总。

```text
/proc/<pid>/smaps_rollup
      │
      ├── Pss:          共享页按映射数分摊
      ├── Private_Dirty: 私有部分
      └── Shared_Clean:  共享代码/库页
```

**好处**：共享页按比例分摊，接近真实物理占用；还能拆出每个 shim 的私有部分。

**代价**：需要 root 读 `smaps_rollup`；PSS 会随共享者数量变化，不是固定值；进程需要自己枚举，不能像 cgroup 那样天然隔离容器。

### §3.3 cgroup 口径

**做法**：只读 Docker 自身的两个 cgroup，不读 `docker-<id>.scope`。

```text
/sys/fs/cgroup/system.slice
├── docker.service/memory.{current,stat}      ← 只读这个
├── containerd.service/memory.{current,stat}  ← 和这个
└── docker-<id>.scope/...                     ← 不读（容器内业务）
```

**好处**：cgroup 天然把容器内进程排除在外；cgroup v2 账本稳定；可以把 `anon`、`file`、`kernel` 拆开看。

**代价**：`memory.current` 包含可回收的 page cache；共享页只记在“第一个触发”的 cgroup，per-container 的 `file` 不能严格相加；必须区分 `anon + kernel` 与 `memory.current`。

## §4 测量结果

### §4.1 Docker 底座总览

下表是两组场景只计算 Docker 底座、不含容器内业务进程的结果。

| 项目 | S1 进程数 | S1 RSS | S1 PSS | S2 进程数 | S2 PSS |
|:--|--:|--:|--:|--:|--:|
| dockerd | 1 | 95.4 MiB | 93.2 MiB | 1 | 70.9 MiB |
| containerd | 1 | 57.7 MiB | 56.3 MiB | 1 | 46.4 MiB |
| containerd-shim | 13 | 每个约 16.0–16.6 MiB | 合计 68.1 MiB；每个 5.12–5.49，均值 5.23 | 0 | 0 |
| **合计** | **15** | — | **约 217.5 MiB** | **2** | **约 117.3 MiB** |

- S1：13 个容器运行态，包含 13 个 shim。
- S2：0 个容器、0 个 shim，保留 25 个 images，即 `M0-cold-deployed`。
- S2 的 RSS 未列入；S2 的 PSS 是稳定采样值。

### §4.2 cgroup 口径

cgroup 内存公式 = 常驻内存 + 可随时归还的内存（file内存 − 常驻file内存）+ kernel分配内存

技术写法：

```text
cgroup current ≈ PSS +（file − Pss_File）+ kernel
```

#### §4.2.1 与 §4.1 的 PSS 对账

严格式为 `current = PSS +（file − Pss_File）+ kernel +（anon − Pss_Anon）`；本文数据中 `anon − Pss_Anon ≈ 0`，所以省略。

| 公式项 | 代指 |
|:--|:--|
| 常驻内存 | PSS；`docker.service` 取 dockerd，`containerd.service` 取 containerd + shim |
| file内存 | cgroup `memory.stat file` |
| 常驻file内存 | 对应进程 `smaps_rollup` 的 `Pss_File` 加总，即已映射进进程的 file 页 |
| 可随时归还的内存 | `file内存 − 常驻file内存`，即 `file − Pss_File`；未计入 PSS 的 file 页，是 page cache 的主体，但其中 `active_file` 未必立即回收。S2 的 `docker.service` 这项可以为负，因为 dockerd 的映射 file 页记在别的 cgroup |
| kernel分配内存 | cgroup `memory.stat kernel` |
| 公式合计 | `常驻内存 + 可随时归还的内存 + kernel分配内存` |
| 差额 | 公式合计 − 实测 `current`；来自四舍五入和快照波动 |

| cgroup | 场景 | §4.1 对应 PSS | 常驻内存 / PSS（MiB） | file内存（MiB） | 常驻file内存 / Pss_File（MiB） | 可随时归还的内存 / file − Pss_File（MiB） | kernel分配内存（MiB） | 公式合计（MiB） | 实测 current（MiB） | 差额（MiB） |
|:--|:--|:--|--:|--:|--:|--:|--:|--:|--:|--:|
| docker.service | S1 | dockerd PSS | 93.2 | 126.6 | 55.3 | 71.3 | 4.9 | 169.4 | 169.3 | +0.1 |
| containerd.service | S1 | containerd PSS + shim PSS | 56.3 + 68.1 = 124.4 | 90.2 | 36.3 + 12.0 = 48.3 | 41.9 | 7.5 | 173.8 | 173.6 | +0.2 |
| docker.service | S2 | dockerd PSS | 70.9 | 0.0 | 50.2 | -50.2 | 0.6 | 21.3 | 21.4 | -0.1 |
| containerd.service | S2 | containerd PSS | 46.4 | 71.0 | 33.4 | 37.6 | 0.7 | 84.7 | 84.8 | -0.1 |

`Pss_File` 是同一口径的实测值；由于快照时刻略有差异，公式合计与 `current` 会有 0.1–0.2 MiB 的舍入差。真正「可优先回收」的部分还要看 `inactive_file + slab_reclaimable`；本表只做 PSS 与 `current` 的对账，不做回收估算。

S2 的 `docker.service` 出现 `file − Pss_File = -50.2`，不是算错：dockerd 的 50.2 MiB 映射 file 页记在别的 cgroup，所以 `docker.service` 的 cgroup `file` 只有 0.0；公式用负值抵掉，仍然成立。

三种口径的读数：

| 场景 | `anon + kernel` | PSS 加总 | `memory.current` |
|:--|--:|--:|--:|
| S1：13 容器 | **126.3 MiB** | **约 217.5 MiB** | 342.9 MiB |
| S2：0 容器 | **35.1 MiB** | **约 117.3 MiB** | 106.1 MiB |

### §4.3 shim 分布

| 统计 | PSS |
|:--|--:|
| 最小值 | 5.12 MiB |
| 最大值 | 5.49 MiB |
| 平均值 | 5.23 MiB |
| 合计 | 68.05 MiB |
| 每个 Private_Dirty | 约 4.2–4.7 MiB |
| 每个 Shared_Clean | 约 11.9–12.0 MiB，13 个分摊约 0.9 MiB |

S2 为 0 容器，shim 数为 0，因此没有 shim 分布可量。

结论：

- 每个 shim 的 **平均分摊成本约 5.2 MiB**。
- 多开一个容器的 **边际成本约 4.3 MiB**；共享的约 0.9 MiB 已经在内存里，不需要再加一份。

### §4.4 读数解释

- **RSS 与 PSS 的差距**：S1 的 13 个 shim，RSS 合计约 210.6 MiB，但 PSS 合计只有 68.1 MiB。差距来自共享代码页被 RSS 重复计算，所以底座结论不应使用 RSS 直接相加。
- **PSS 与 anon + kernel 的差距**：S1 的 PSS 217.5 MiB 高于 anon + kernel 126.3 MiB，因为 PSS 还计入常驻的代码页（file-backed clean）；两者回答的是不同问题，不能混用。
- **engine 部分**：S1 的 dockerd + containerd PSS 为 93.2 + 56.3 = **149.5 MiB**；S2 为 70.9 + 46.4 = **117.3 MiB**。后者就是 M0-cold-deployed 的 engine 部分。
- **S2 仍有 117.3 MiB PSS**：0 容器不等于 Docker 不工作；dockerd 和 containerd 仍在监听 API、维护 image metadata 与 content store。S2 的 `containerd.service` 有 71.0 MiB file，是 image/layer 的 page cache，可回收。
- **PSS 可以大于 cgroup current**：S2 的 `docker.service` PSS 70.9 MiB，但 cgroup current 只有 21.4 MiB；差额是映射进 dockerd、但记在别的 cgroup 的 file 页。公式中的 `file − Pss_File` 会变成负值来抵掉。
- **单次快照**：shim 的 PSS 会随运行波动；S1 本次为 5.12–5.49 MiB，另一时刻曾看到 5.12–5.62 MiB。dockerd / containerd 的 PSS 也会有约 1 MiB 级波动。S2 的最终值是在不跑 Docker CLI 查询下采样；`docker images` / `docker system df` 会让 dockerd 的 anon/PSS 暂时增加约 2 MiB。

## §5 结论与限制

### §5.1 当前结论

- **S2（0 容器，M0-cold-deployed）**：Docker 底座不可回收部分约 **35.1 MiB**，PSS 约 **117.3 MiB**，`memory.current` 约 **106.1 MiB**。
- **S1（13 容器）**：Docker 底座不可回收部分约 **126.3 MiB**，PSS 约 **217.5 MiB**，`memory.current` 约 **342.9 MiB**。
- 两组相减，以 13 个真实容器平均：

| 指标 | S1 13 容器 | S2 0 容器 | 差 | 每容器平均 |
|:--|--:|--:|--:|--:|
| cgroup current | 342.9 | 106.1 | +236.8 | +18.2 |
| cgroup anon + kernel | 126.3 | 35.1 | +91.2 | +7.0 |
| PSS | 217.5 | 117.3 | +100.2 | +7.7 |
| dockerd PSS | 93.2 | 70.9 | +22.3 | +1.7 |
| containerd PSS | 56.3 | 46.4 | +9.9 | +0.8 |
| shim PSS | 68.1 | 0 | +68.1 | +5.2 |

- **每加一个真实容器，平均约 +7.7 MiB PSS**：shim 5.2 + dockerd 1.7 + containerd 0.8。
- 这是**真实容器**的平均，不是空容器的 `ΔM`；空容器的 daemon 增量可能更低，仍需实验。
- 0 容器时仍有 117.3 MiB PSS，主要是 Docker 平台待命成本；其中 `containerd.service` 的 71.0 MiB file 是 image/layer page cache，可回收。
- 正式口径：不可回收看 `anon + kernel`；含共享代码页看 PSS；含缓存账本看 `memory.current`；不要用 RSS 直接相加。

### §5.2 限制

| 限制 | 影响 |
|:--|:--|
| S1 / S2 为不同 VM 的快照 | 差值是近似，不是同一台 VM 的前后对比；但构建版本相同 |
| S2 是 M0-cold-deployed | 保留 25 images，不等于空 data-root 的 bare engine |
| 每容器 7.7 MiB 是真实容器平均 | 空容器 `ΔM` 仍需受控实验 |
| 单次快照 / 查询扰动 | 数值会随运行波动；跑 `docker images` 会让 dockerd 暂时增加约 2 MiB |
| cgroup 共享页 first-touch | per-container 的 `file` 不能严格相加；PSS 可能大于 cgroup current |
| gnmi 是 `PidMode=host` | `docker exec gnmi ps` 会看到 host 的 dockerd/containerd，但那些不在 gnmi cgroup；容器数据应以 cgroup 为准 |

## §6 附录 A：13 个容器总量明细

下表是每个容器 `docker-<id>.scope` 的读数，**包含容器内业务进程**，不是 Docker 底座。

| 容器 | current | anon | file | kernel | peak |
|:--|--:|--:|--:|--:|--:|
| snmp | 70.6 | 51.6 | 13.5 | 5.6 | 83.1 |
| mgmt-framework | 95.4 | 41.1 | 50.0 | 4.3 | 128.4 |
| lldp | 63.9 | 49.8 | 10.5 | 3.6 | 79.9 |
| eventd | 36.0 | 28.5 | 4.9 | 2.7 | 55.7 |
| gnmi | 166.2 | 99.0 | 61.5 | 5.7 | 168.7 |
| radv | 32.0 | 22.4 | 7.1 | 2.5 | 51.7 |
| bgp | 156.0 | 111.1 | 38.6 | 6.2 | 187.3 |
| syncd | 48.9 | 27.1 | 17.8 | 4.1 | 69.3 |
| teamd | 37.9 | 26.6 | 8.0 | 3.3 | 53.6 |
| sysmgr | 35.5 | 25.3 | 7.9 | 2.3 | 55.0 |
| swss | 140.0 | 70.3 | 58.3 | 11.4 | 228.6 |
| pmon | 115.4 | 81.6 | 26.2 | 7.6 | 139.7 |
| database | 104.4 | 33.6 | 63.1 | 7.6 | 113.9 |
| **合计（13 容器）** | **1102.2** | **668.0** | **367.4** | **66.9** | **1414.9** |

说明：

- 合计行的 `current` / `anon` / `file` / `kernel` 是 13 个容器的加总；`peak` 是各容器 peak 的加总，不是同一时刻的整体峰值。
- 合计 `current` 1102.2 MiB 中含 367.4 MiB `file` page cache，不能直接当成真实压力。
- `current` 含 page cache，不能直接当成私有占用。
- 容器之间的 anon 差异来自容器内进程数量与类型；例如 radv 只有 3 个进程，bgp 有 11 个 FRR daemon。
- 这部分是业务进程的账，不是 Docker 底座；不要把这张表的总和加到 §4.1 的底座上。

## §7 附录 B：复现命令

以下命令均为只读，不会停止容器。

### §7.1 基本信息

```bash
show version
sudo docker ps --format '{{.Names}}\t{{.Image}}'
```

### §7.2 Docker 底座进程的 RSS / PSS

```bash
sudo bash -c '
for n in dockerd containerd; do
  for p in $(pgrep -x "$n"); do
    rss=$(awk "/^VmRSS:/{print \$2}" /proc/$p/status)
    pss=$(awk "/^Pss:/{print \$2}" /proc/$p/smaps_rollup)
    awk -v n="$n" -v p="$p" -v r="$rss" -v s="$pss" \
      'BEGIN{printf "%s pid=%s RSS=%.1f MiB PSS=%.1f MiB\n", n, p, r/1024, s/1024}'
  done
done
'
```

### §7.3 所有 shim 的 PSS 分布

```bash
sudo bash -c '
tot=0; cnt=0; min=999999; max=0
for p in $(pgrep -x containerd-shim); do
  v=$(awk "/^Pss:/{print \$2}" /proc/$p/smaps_rollup)
  tot=$((tot+v)); cnt=$((cnt+1))
  [ $v -lt $min ] && min=$v
  [ $v -gt $max ] && max=$v
done
awk -v t=$tot -v c=$cnt -v mn=$min -v mx=$max \
  "BEGIN{printf \"n=%d sum=%.2f MiB min=%.2f max=%.2f mean=%.2f MiB\n\", c, t/1024, mn/1024, mx/1024, t/c/1024}"
'
```

### §7.4 Docker 底座 cgroup

```bash
sudo bash -c '
for s in docker.service containerd.service; do
  b=/sys/fs/cgroup/system.slice/$s
  echo "--- $s ---"
  awk "{printf \"current=%.1f MiB\n\", \$1/1048576}" $b/memory.current
  awk "/^(anon|file|kernel) /{printf \"%-8s %.1f MiB\n\", \$1, \$2/1048576}" $b/memory.stat
  [ -f $b/memory.peak ] && awk "{printf \"peak=%.1f MiB\n\", \$1/1048576}" $b/memory.peak
done
'
```

### §7.5 单个容器的 cgroup

```bash
id=$(sudo docker inspect -f '{{.Id}}' database)
b=/sys/fs/cgroup/system.slice/docker-$id.scope
awk '{printf "current=%.1f MiB\n", $1/1048576}' $b/memory.current
awk '/^(anon|file|kernel) /{printf "%-8s %.1f MiB\n", $1, $2/1048576}' $b/memory.stat
```
