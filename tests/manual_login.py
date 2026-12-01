"""手动运行真实 Glassnode 登录；不要提交填写后的真实凭据。"""

from glassnode_web_client import login


USERNAME = ""
PASSWORD = ""


def main():
    if not USERNAME or not PASSWORD:
        raise SystemExit("请先在 tests/manual_login.py 中设置 USERNAME 和 PASSWORD")

    cookie = login(USERNAME, PASSWORD)
    if cookie is None:
        raise SystemExit("Glassnode 登录失败，未获得有效 cookie")

    print("Glassnode 登录成功")
    print(f"cookie: {cookie}")


if __name__ == "__main__":
    main()
