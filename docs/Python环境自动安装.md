# Python 环境自动安装

目标：换机器 / 换终端 / 换 Python 解释器后首次运行 TAS 时，不靠人工记 pip 命令；依赖只装到可写目录，**同一环境已就绪后永不重复安装**，且不影响系统 Python、仓库受跟踪内容或既有选股功能。

## 何时自动安装

常用 CLI 入口在作为脚本启动时调用 `scripts.bootstrap_env.py` 的 `activate_runtime_or_exit()`：

`analyze.py`、`scripts/session_start.py`、`scripts/realtime_scan.py`、`scripts/cloud_select.py`、`scripts/tdx_local_scan.py`、`scripts/tdx_financial_screen_all.py`、`scripts/validate_financial_sources.py`、`scripts/prefetch_long_history.py`、`scripts/auto_release.py`、`scripts/publish_gitee.py`、`scripts/remote_status.py`、`scripts/versionctl.py`、`scripts/cleanup.py`。

每次启动只按顺序做环境探测：

1. 当前解释器已能导入所需包且版本满足 → 直接用，不安装、不写状态；
2. 环境变量 `TAS_DEPS_DIR` 指向的目录已就绪 → 加入 `sys.path/PYTHONPATH`，不安装；
3. 仓库父目录共享 `_deps`（本工作区已有）已就绪 → 直接复用，不安装；
4. 项目专属运行时目录已就绪 → 直接复用，不安装；
5. 全部缺失 → **仅此时**创建可写运行时目录并用当前 Python 的 pip `--target` 安装。

运行时目录按 `(仓库绝对路径, 主机名, Python 可执行路径, Python 版本, cache tag)` 派生指纹；同一机器同一 Python 后续只读探测；换机/换解释器/换路径后的第一次运行才会安装到新的目录。新终端只是共享同一用户目录缓存，不会反复安装。

## 安装位置与可写边界

- 默认：`<仓库父目录>/.tas_runtime/<仓库名>-<路径哈希>/deps-<python tag>-<指纹>`；
- 可用环境变量 `TAS_RUNTIME_DIR` 指定可写根（实际仍在其中建项目子目录）；仓库父目录不可写则回退 `~/.tas_runtime/<...>`；
- pip 缓存/临时文件放在同一可写运行时目录内（`pip-cache/`、`tmp/`），日志在 `logs/pip-install-last.log`；
- **不写系统 Python、不写 Program Files、不需要管理员权限、不写仓库受跟踪文件**；依赖运行时目录在仓库外，`cleanup.py` 不会删除它（属必要依赖缓存，不是残留）。云端基线的环境指纹初始化状态优先写克隆实例的 `.git/tas_runtime/`（无 `.git` 时落上述运行时目录），不进受跟踪树，使自动重建只在换机/换终端/换解释器/换路径后的首次运行发生。

## 依赖范围

- `core`：numpy、pandas、dulwich、pytdx、tdxdata；
- `cloud`：baostock、pymupdf、pdfplumber（PDF 证据可重算选项）；
- 自动入口默认安装 `core + cloud`（覆盖本地选股、统一同步/发布、巨潮/云端可选路径）；
- `dev`（pytest、pyflakes）不自动装；需要测试时 `python scripts/bootstrap_env.py ensure --groups dev` 或 `--groups core,cloud,dev`。

## 手工命令

```bash
python scripts/bootstrap_env.py check      # 只读探测，不安装、不写盘
python scripts/bootstrap_env.py ensure     # 已就绪直接返回；缺失才装到可写目录
python scripts/bootstrap_env.py ensure --groups core,cloud,dev --json
```

`check` 退出码 0 已就绪 / 1 缺少依赖；`ensure` 失败退出码 2，不输出 Python traceback 误导，错误指向 pip 日志，下一次运行可安全重试（失败不会假标就绪）。安装后有锁文件防止多进程并发重复安装，安装结果必须通过导入+最低版本探测才写入 `state.json`。

## 实测

- 无手动 `PYTHONPATH`：`python analyze.py --help`、`python scripts/realtime_scan.py --help` 自动复用共享 `_deps` 成功退出 0；
- 有共享 `_deps` 时不会创建 `.tas_runtime`、不会调用 pip；
- 临时隔离目录真实联网 pip 测试：首次 `ensure --groups dev` 下载并安装 pytest/pyflakes 到临时可写目录（`installed:true`），第二次 `ensure` 返回 `installed:false` 未再安装；验证后临时目录删除；
- 单元测试 `tests/test_bootstrap_env.py` 覆盖依赖声明一致、版本比较、复用现有依赖不安装、首次安装一次/二次跳过、失败不改环境、入口守卫覆盖。

注意：在受限 DSH 沙箱里 pip 的临时文件解包可能被系统权限拒绝（非代码错误）；请用当前用户正常权限运行终端或由代理以用户权限执行一次。安装失败会明确报错并保留日志，不会破坏其他功能。
