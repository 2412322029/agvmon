import json

from util.core.realtime_keys import project_tag
from util.core.config import r


# 获取所有机器人状态
def get_all_robot_status(rdstag=None):
    """从 Redis 获取所有机器人状态。

    状态按 ``<项目 id>:<地图代码>:ROBOT_STATUS`` 分地图存储；这里把所有地图的
    hash 合并成一份，同一机器人若出现多次以最后读到的为准（写入侧会清理旧地图）。
    """
    tag = rdstag or project_tag()
    robots = {}
    robot_map_hash = r.hgetall(f"{tag}:ROBOT_MAP")
    for key in r.keys(f"{tag}:*:ROBOT_STATUS"):
        name = key.decode("utf-8", "ignore") if isinstance(key, (bytes, bytearray)) else str(key)
        parts = name.split(":")
        map_code = parts[1] if len(parts) >= 3 and parts[2] == "ROBOT_STATUS" else ""
        robot_status = r.hgetall(key)
        for robot_id, status_json in robot_status.items():
            known_map = robot_map_hash.get(robot_id)
            if isinstance(known_map, (bytes, bytearray)):
                known_map = known_map.decode("utf-8", "ignore")
            if known_map and str(known_map).strip().upper() != map_code:
                continue
            robot_id_str = robot_id.decode("utf-8")
            try:
                status = json.loads(status_json.decode("utf-8"))
                robots[robot_id_str] = status
            except json.JSONDecodeError:
                continue
    return robots