"""一次读取用户提供的聚合文件，按名单索引视频，不发网络请求。"""
import json
from pathlib import Path

from ..models import Batch
from .records import parse_video, video_fields


class LocalSource:
    def __init__(self, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        self.start = data["start"]
        self.end = data["end"]
        if not (type(self.start) is int and type(self.end) is int and 0 < self.start < self.end):
            raise ValueError("导入区间必须为递增的秒级时间戳")
        if not isinstance(data["users"], list):
            raise ValueError("名单必须是数组")
        self.window = (self.start, self.end)
        self.users = []
        seen = set()
        for user in data["users"]:
            mid = str(user["mid"])
            if mid in seen or not mid.isdecimal() or not isinstance(user["uname"], str):
                raise ValueError("名单格式错误或重复")
            seen.add(mid)
            self.users.append({"mid": mid, "uname": user["uname"]})
        covered = {str(mid) for mid in data["covered"]}
        self.index = {mid: [] for mid in seen & covered}
        if not isinstance(data["videos"], list) or not isinstance(data["covered"], list):
            raise ValueError("视频和覆盖名单必须是数组")
        for video in data["videos"]:
            mid = str(video["mid"])
            if mid in self.index:
                self.index[mid].append(video_fields(video))

    def roster(self):
        return "本地导入", self.users

    def fetch(self, starts, end):
        batch = Batch()
        for mid, start in starts.items():
            if mid not in self.index or start < self.start or end > self.end:
                batch.errors[mid] = "文件未覆盖完整区间"
            else:
                try:
                    batch.posts[mid] = [parse_video(post) for post in self.index[mid]]
                except ValueError:
                    batch.errors[mid] = "投稿格式异常"
        return batch
