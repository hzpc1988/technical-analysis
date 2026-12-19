# 新机零 Python 安装（Windows x64）

适用：可联网的 Windows x64、有 PowerShell、对安装目录有写权限。无需 Git、无需预装 Python、无需管理员权限；只写私有运行时/目标目录/仓库外凭据，不改 PATH、注册表、系统 Python。

## 一条命令

把 [setup.ps1](https://gitee.com/rising-of-the-dragon/technical-analysis/raw/master/setup.ps1) 保存到本机任意位置，然后：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

可选参数：

```powershell
# 指定安装位置；默认 DSH 默认工作区\technical-analysis-stock-selection
-Dest "D:\DSH\workspace\technical-analysis-stock-selection"

# 私密令牌文件：导入到仓库外的凭据文件（值不出现在命令行、不打印、不入库）
-GiteeTokenFile "C:\private\gitee.txt"
-GiteeUser "your-gitee-login"    # 仅当源文件是裸 token 时需要

# 只探测 Python，不下载/不安装
-DiscoverOnly

# 测试便携 Python 路径：忽略系统 PATH/常见安装目录
-IgnoreSystemPython

# 指定可写运行时目录或 pip 镜像
-RuntimeDir "D:\writable\tas-python"
-PipIndexUrl "https://mirrors.aliyun.com/pypi/simple/"
```

也支持预先下载官方包：`-PythonZipPath <python-3.13.1-embed-amd64.zip>`、`-PipWheelPath <pip-25.3-py3-none-any.whl>`、`-RemoteSyncPath <remote_sync.py>`（离线只适用于已有对应文件）。

## setup.ps1 做什么

1. 发现已有可用 Python ≥3.10 且带 pip；`-IgnoreSystemPython` 时只找/装私有运行时。
2. 找不到时下载 python.org 官方 embeddable ZIP 3.13.1 amd64，固定 SHA-256：
   `7b7923ff0183a8b8fca90f6047184b419b108cb437f75fc1c002f9d2f8bcec16`。
3. 再下载官方 PyPI 的 pip 25.3 wheel，固定 SHA-256：
    `9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd`；
    同时下载固定 SHA 的 setuptools 80.9.0（`062d3422...f306922`）与 wheel 0.45.1
    （`708e7481...17248`）到同一个私有 `Lib/site-packages`，启用 embeddable 的 `import site`。
    pytdx 官方只有 sdist，embeddable `._pth` 隔离模式不会让 pip 的 build-isolation 临时
    `PYTHONPATH` 生效；setup 只对便携解释器设 `TAS_PIP_NO_BUILD_ISOLATION=1`，用上述私有
    setuptools/wheel 构建 pytdx，不依赖系统 Python、不改系统 site-packages。
4. 用该 Python 执行 Gitee 上的官方 `remote_sync.py install`：下载该 commit 的整棵跟踪树，
   逐文件核对 Git blob SHA/大小，再按发布 manifest 核对 SHA-256/大小。
5. 调 `scripts/bootstrap_env.py ensure`：将 core+cloud 运行依赖装到项目专属可写运行时目录
   （默认 `<仓库父目录>/.tas_runtime/<repo-hash>/deps-<python指纹>`）。
6. 调 `scripts/bootstrap_baseline.py init-environment`：从云端封存归档恢复并校验 57 个基线文件。
7. 如给了 `-GiteeTokenFile`：调 `scripts/configure_gitee_token.py` 写入仓库外私有凭据。
8. 跑离线合成自检 `python -m tas selftest`，并输出人工事项提醒（通达信/Gitee 令牌）。

退出码：0 成功；1 安装失败；2 参数错误；3 `-DiscoverOnly` 没找到 Python。失败不会假装 `BOOTSTRAP_OK`。

## 只读终端不需要 Gitee 写令牌

- `setup.ps1` 与 `remote_sync.py install` 只读公开 Gitee；匿名公共额度即可，令牌只是可选提速。
- `remote_sync.py install` 安装的只读副本有 `.tas_install.json`；`remote_status.local_snapshot` 会识别该状态。
- 只读安装副本缺少 `_secrets/gitee_credential.txt` 时，`gitee_auth.load_credentials(... allow_missing_file=True)`
  仅对带 `.tas_install.json` 的只读副本允许匿名公共额度（普通 Git 开发 clone 仍保持“配置路径缺失则失败关闭”）。
- 需要推送/发布时才需要有效 Gitee 令牌：`-GiteeTokenFile` 或之后配置 `GITEE_USER/GITEE_TOKEN` / 运行
  `python scripts/configure_gitee_token.py --source <私密文件>`。令牌不写入仓库。

## 换机/新终端首次提醒

`setup.ps1` 成功结尾、以及 `session_start.py` / `realtime_scan.py` 在新环境第一次运行，会提醒：

- **安装通达信并下载更新数据**：默认检测 `D:\app\new_tdx64` 的 `vipdoc` 与 `T0002\hq_cache\gbbq`；
  装在别处时给命令传 `--tdx-root <路径>`。程序只能检测目录，无法替你确认 TDX 客户端内数据已刷新。
- **确认/配置 Gitee 令牌**：显示已配置或未配置（不显示令牌值）；只读使用可不配写令牌。

提醒每环境指纹只显示一次，状态在 `.git/tas_runtime/setup-reminder-<指纹>.json`（无 .git 时在可写运行时目录）。
`python scripts/setup_reminder.py --force` 可重新显示，`--lines-only` 只打印不写状态。

## 只读副本更新

```powershell
python remote_sync.py install --dest "<已安装目录>" --workers 12
```

已有 `.tas_install.json` 时会逐文件跳过已一致文件；如检测到本地手工修改会拒绝覆盖（`--force` 才覆盖），
中断后重试可安全续装（状态标记 `installing`，成功后 `installed`）。需要作为开发仓库提交/发布时仍用 Git clone。

## 实测验收

- `remote_sync.py install` 真实联网安装最终发布 v2.30.2：2315/2315 个跟踪文件逐文件校验、
  215 个发布文件 SHA-256 逐个一致；`.tas_install.json` 记录安装身份，基线 58 文件由
  `bootstrap_baseline.py init-environment` 从封存归档恢复。
- `tests/test_zero_python_setup.py` 覆盖：安装逐文件校验/篡改失败、非空陌生目录拒绝、本地修改保护与 `--force`、
  令牌私密导入/不打印/拒绝写入仓库、每环境只提醒一次、安装副本匿名只读规则、setup 固定 SHA 与入口守卫。
- 隔离全链路真实验收（Windows PowerShell 5.1，`-IgnoreSystemPython`）：系统 Python 被忽略 →
  下载并校验 python.org embeddable 3.13.1 → 下载并校验 pip 25.3/setuptools 80.9.0/wheel 0.45.1 →
  `remote_sync.py install` 逐文件校验安装 → `bootstrap_env` 在可写运行时装好全部 core+cloud 依赖 →
  恢复 57 个基线 → `tas selftest` 合成链路通过 → 输出换机提醒 → `BOOTSTRAP_OK`。
  演练目录随后全部删除；未修改系统 Python/PATH/注册表。
- 只读安装副本匿名验收：临时移走演练凭据、不设 GITEE 环境变量，`session_start.py` 退出 0 并显示
  `anonymous:installed-copy`、远端/本地 0 差异、`versionctl verify --full` 通过；同环境提醒不重复。
