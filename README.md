# Hermes 微信插件

```sh
hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot
hermes plugins enable wechat-onebot-platform
hermes plugins list
hermes plugins update wechat-onebot-platform
```

更新时以 `plugins list` 返回的实际键为准。按 [SETUP.md](SETUP.md) 设置平台、令牌、原生 ID 权限和 SolWind 端点。Git 子目录安装到用户插件目录，无需修改 Hermes 核心。

客户端随插件内置在 `_vendor/`，无需单独安装。普通索引依赖由 Hermes PM 管理；若提示依赖缺失，执行 `hermes pm repair`，再用 `hermes plugins doctor` 检查。依赖声明均带版本上界。

测试自包含于 `test_adapter.py`，按 [统一验证说明](../../README.md) 在固定上游框架中执行。依赖固定与发布流程也见该说明。
