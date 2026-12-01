# glassnode-web-client

非官方的 Glassnode Web 客户端。

## 安装

```bash
pip install "git+https://github.com/lucidopcode/glassnode-web-client.git"
```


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

该包不会保存账号、密码或 cookie 到磁盘。

