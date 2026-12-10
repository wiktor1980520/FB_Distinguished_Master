"""选剧程序入口：只负责登录上游、拉取素材并上传服务端。"""
from wangpai_client import main

if __name__ == "__main__":
    main("pull")
