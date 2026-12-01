# glassnode-web-client

非官方的 Glassnode Web 客户端。目前仅提供与 `data-scraper` 中
`GlassNodePatchright` 相同的登录流程，并返回可直接用于 HTTP `Cookie`
请求头的字符串。

## 安装

```bash
pip install "git+https://github.com/<owner>/glassnode-web-client.git"
```

登录流程依赖 Patchright/Chromium 和本机 `ffmpeg`。首次运行前，请按
Scrapling/Patchright 的要求准备浏览器运行环境。

## 使用

```python
from glassnode_web_client import login

cookie = login("your-email@example.com", "your-password")
if cookie is None:
    raise RuntimeError("Glassnode login failed")

headers = {"Cookie": cookie}
```

也可以直接使用兼容类：

```python
from glassnode_web_client import GlassNodePatchright

client = GlassNodePatchright("your-email@example.com", "your-password")
cookie = client.login()
print(client.login_success)
```

## 返回值

- 登录且 cookie 校验成功：返回 `name=value; name=value` 格式的字符串。
- 登录失败、cookie 校验失败或同机已有线程或进程正在登录：返回 `None`。

登录入口使用进程内线程锁和系统临时目录中的进程间文件锁。同一台机器、同一
OS 用户下的多个项目或多个 Python 进程不会同时执行登录；已有登录进行时，
其他调用会立即返回 `None`，不会排队等待。

锁目录通过 Python 的 `tempfile.gettempdir()` 在运行时确定，没有硬编码 Windows
或 Linux 的绝对目录。在单个 Docker 容器中，多线程和多进程会共享该文件锁。
如果部署为多个容器，必须把同一个本地 volume 挂载为各容器的临时目录；未共享
文件系统的容器无法通过文件锁互斥。

该包不会保存账号、密码或 cookie 到磁盘。

