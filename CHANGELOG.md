## V1.2.0（本地升级包）

- 每轮先处理到期的历史源清理，再逐项上传；每项完成后先尝试清理对应源，再处理下一项。沿用原有校验、退避和暂停机制。串行运行，慢速 AList 请求仍可能延迟下一项。
- 原 JSON 输出不变。运行 watch -n 5 '115-workflow list --table' 查看阶段，TRY 是上传流程尝试次数，不代表进度百分比。
- 仅移除队列记录：先用 115-workflow list 核对 ID 和 GID。确认无上传或清理后 systemctl stop aria2-115-workflow.service，再执行 115-workflow remove ID --gid GID --confirm（替换 ID 和 GID）。完成后 systemctl start aria2-115-workflow.service。只删除两张表内对应记录，不删文件；可用于取消等待任务或逐条清理历史。运行中、清理未完成的 completed、uploading 或 cleaning 均拒绝。删除会移除去重依据，重复 Hook 可能再次入队。此管理操作即使 dry_run=true 也会写队列。
- 仅为 115driver 设置代理：在 /etc/aria2-115-workflow/environment 添加 WORKFLOW_DRIVER_PROXY=socks5://USER:PASSWORD@HOST:1080，特殊字符需 URL 编码。若不需要旧的通用 HTTP_PROXY/HTTPS_PROXY，请移除相应行。未设置新变量则保持原有环境。仅向驱动子进程设置标准代理变量，是否采用由驱动及 OSS SDK 决定。不要把凭据提交到 Git。
- 本地升级：解压后进入项目目录，先 bash install.sh --dry-run --no-restart-aria2，核对路径并确认空闲后执行 bash install.sh --no-restart-aria2 --restart-workflow。沿用原配置和数据库，无需迁移。以下 GitHub 安装说明需先发布对应 Release 才能下载该版本。

# V1.1.2 — 2026-12-14
- 禁用 115driver 自动安装、下载、编译和覆盖；仅检查已有可执行文件。
- 移除 vendor、driver_bundle.py、install-driver.sh，减小公开仓库及 Release 体积。
- 保留现有工作流、配置、登录凭据、SQLite 队列及 GitHub 在线安装能力。

# V1.1.1 — 2026-12-14
- 源文件清理简化为 completed + 原本地文件字节数等于 AList 源文件字节数；保留域名、路径白名单和单文件检查。
- 去除源文件 SHA1 校验、流式下载及再次调用 115driver 验证，原上传及本地清理流程保持不变。
- 兼容 V1.1.0 的配置、持久化源任务及删除意图，历史绑定无需 SHA1。
- list 增加 size 字段；57 项模拟测试通过。

# V1.1.0 — 2026-12-14
- 新增默认关闭的 AList/PikPak 源文件清理，严格保留 115 副本。
- 自动识别 Aria2 下载 URI，独立 sources SQLite 表、失败退避、恢复与历史任务显式绑定。
- 双端 SHA1/大小校验、来源域/路径白名单、受限 HTTPS 流式哈希、删除后刷新确认。
- 保留 V1.0.2 的离线驱动包与一键安装、原配置和队列；新增 19 项源清理模拟测试。

# V1.0.2 — 2026-12-11
- 默认一键安装，无需附加 Hook 或 RPC 同步参数。
- 内置原审计提交 35be3084 的 ARM64/AMD64 静态编译 115driver，校验 SHA256 与 ELF 架构，保留现有驱动。
- 自动识别 systemd Aria2 服务和实际配置文件，拒绝歧义及危险配置覆盖。
- 默认同步 RPC Secret，运行时以只读 RPC 检查认证；不泄露凭据。
- 新 Hook 仅在检测到 Aria2 无活动/等待任务时自动重启；否则延后。
- 新增 12 项测试，合计 37 项通过。
- 不修改工作流 runtime 或 SQLite schema。

# V1.0.1 — 2026-12-11
- 修复 /opt 原地安装时 install 复制自身报错。
- 新增安装预览、配置自动识别、可选 Hook 接入与 RPC 密钥同步。
- 保留已有正式配置和数据库，升级默认不重启服务。
- 敏感环境变量权限、文件原子替换、安装备份、部署失败回滚尝试。
- 新增 12 项安装器测试；原有 13 项工作流测试全部保留。
- 上传逻辑、队列 schema、Hook 参数与 V1.0.0 一致。
