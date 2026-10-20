# master 原版构建修复审计与复现入口

审计日期：2026-10-20。适用：Bookworm 原版 SONiC-OTN；不包含 Ubuntu 发行版迁移。

## 结论

先前创建的 master 仅指向 `9ea9ac7c30447f768f41335a4bcd6c979cec6a1e`，与历史分支 otn_pre_202411 相同，**没有包含本地后续未提交修复**。本次将 66 个父仓库源码文件的现有修改、4 个子模块补丁、配置示例及历史错误文档纳入后续提交。

这使 master 成为“包含已知本地构建修复的基线”，但不能称作“已经完整构建验收成功”。原工作区最后的 2026-10-14 日志在四 ASIC 客体 `show version` 阶段失败：`Unable to connect to redis`，随后 `Guest check failed: show version (exit 1)`。有 `.bin`、单 ASIC 和四 ASIC `.img` 不等于最终 `.img.gz` 构建成功；该次未见最终压缩产物。当前没有在磁盘不足的本机重新全量构建。

## 错误与落地位置

| 历史记录 | 本次归档位置或处理方式 | 状态 |
|---|---|---|
| 错误一 j2cli / Python imp | 宿主环境依赖，不属于 SONiC 源码；新机器需验证 `j2 --version` | 仍需宿主配置，不自动安装系统 shim |
| 错误二 Buster security | scripts/build_mirror_config.sh 与原基线模板 | 原版已有部分修复，本次保留 |
| 错误三 Go 下载及管道掩盖错误 | slave 模板、restapi 子模块补丁、Makefile.work pipefail 与 && | 纳入 |
| 错误四至六、八 Bullseye 源 | scripts/build_mirror_config.sh、files/apt/sources.list.j2 | 纳入本地最终快照配置，不叠加中间方案 |
| 错误七 sonicstorage 403 | 构建模板、组件规则、versions-web，kernel/vpp 子模块补丁 | 纳入；保留锁文件校验值 |
| 错误九恢复 ISO 缺失及变量错误 | platform/ot-vs/kvm-image.mk、slave.mk | 纳入 |
| 错误十至十一平台目录缺失 | device/virtual-ot 下单 ASIC 与六 ASIC 目录，共 30 个新增文件 | 纳入，必须重新打包安装器才能生效 |
| 假成功和检查遗漏 | scripts/build_kvm_image.sh、build_image.sh、check_install.py | 移除提前 exit 0；保留真实失败判定与 QEMU 清理 |
| 错误十二 WSL 网络 | Makefile.work 网络选项、tools/buildfix/config.user.wsl.example | 示例提供，不对远端强制设置 1380 MTU |
| 错误十三 OpenSSH 404 | src/openssh/Makefile | 纳入固定 snapshot URL |
| 错误十四至十五 SNMP 派生包 | rules/snmpd.mk、src/snmpd/Makefile | 纳入；旧缓存缺包需重建，不能伪造 stamp |
| 错误十六 SWSS FD 耗尽 | 配置示例中的包级 nocheck | 临时绕过，不是测试根因修复；发布记录必须披露 |
| BMP / GNS3 可执行权限 | BMP 子模块 mode patch、platform/vs/sonic-gns3a.sh | 保留本地必要权限 |
| 最后一次四 ASIC Redis 失败 | target/sonic-ot-vs.img.gz.log 第 7361–7401 行 | 尚未闭环，不删除检查绕过失败 |

详细历史见仓库根目录 [BUILD_ERROR_FIX.md](../../BUILD_ERROR_FIX.md)。其中 Ubuntu 段落是另一条分支的历史资料，不代表 master 已合并相应改造。

## 新 checkout 的操作

在远端有足够磁盘的 Linux 构建机执行。首次登录 GitHub、Docker/KVM 权限及依赖安装按原仓库说明完成；不要在当前磁盘不足的本机启动构建。

```bash
git clone --branch master https://github.com/hedroncannon/sonic-kvm-xz.git
cd sonic-kvm-xz
# 初始化后自动校验并恢复四个子模块补丁。
bash tools/buildfix/make init
# 根据宿主网络实际配置 rules/config.user。
# 仅复现原 WSL 环境时参考 tools/buildfix/config.user.wsl.example。
bash tools/buildfix/make configure PLATFORM=ot-vs
set -o pipefail
bash tools/buildfix/make SONIC_BUILD_JOBS=4 target/sonic-ot-vs.img.gz 2>&1 | tee build.log
```

以后使用 `tools/buildfix/make` 入口；直接 make 不会自动恢复子模块补丁。子模块锁见 submodules.json；父仓库 gitlink 保持原值，补丁是在锁定提交上应用，不依赖未发布的子模块提交。prepare.py 校验 SHA、补丁内容和文件执行位；重复执行不重复应用，遇到不同 HEAD/冲突停止。不提交源码展开目录和缓存。

config.user 被 Git 忽略，因此入库的是明确命名的示例。它记录 WSL 专用网络和 SWSS 临时 nocheck，不能不经审查复制到远端。新机器使用适配自身网络的配置；启用 nocheck 时不得宣称 SWSS 单测通过。

## 验证边界与下一步

本次做源码逐文件哈希比对、补丁恢复/幂等/冲突验证、Shell/Python 语法检查与设备 JSON 解析；完整构建和 VM 业务验收尚未重跑。

四 ASIC 的最后错误需在远端重建后观察 database/databaseN、配置生成与 Redis 就绪情况，区分服务启动时序、配置和持久故障，再提交针对性修复。不得把 `show version` 删除、忽略非零退出码或直接返回成功。只有全量 make 成功、最终压缩产物存在，且新 VM 冷启动及各 ASIC 数据库/业务测试通过，才能将本基线标记为“已验证可成功构建”。

本次只提升 master 与尚未实施的 migration/isulad 基线；Ubuntu 已有专门修复和补丁机制，不自动将整个 master 修复提交合入 Ubuntu，以免重复或覆盖其差异。
