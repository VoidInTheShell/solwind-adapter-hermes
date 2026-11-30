# Hermes 微信插件

```sh
hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot
hermes plugins list
hermes plugins update wechat-onebot-platform
```

更新时以 `plugins list` 返回的实际键为准。按 [SETUP.md](SETUP.md) 设置平台、令牌、原生 ID 权限和 SolWind 端点。Git 子目录安装到用户插件目录，无需修改 Hermes 核心。

Hermes 对直接 Git 依赖的自动安装有限制：在运行 Hermes 的 Python 环境中执行 `python -m pip install -r <已安装插件目录>/requirements.txt`，或用 SETUP 中的 PM 环境方法并将路径替换为已安装插件目录。不要把文档中的源树路径当作用户插件安装路径。

测试自包含于 `test_adapter.py`，按 [统一验证说明](../../README.md) 在固定上游框架中执行。依赖固定与发布流程也见该说明。
