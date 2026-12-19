"""RCS 4.x 地图参数（mapArguments）按项目缓存。

地图参数包含点/线/区域属性的分组树和扁平属性定义（中文名称、排序权重），
供拓扑地图属性面板按 RCS 配置显示。
"""

from __future__ import annotations

import json
import logging
import os

from util.core.projects import cache_root

logger = logging.getLogger(__name__)

MAP_ARGUMENTS_CACHE_NAME = "maparguments.json"


def _empty() -> dict:
    return {"nodeTree": [], "attributes": [], "total": 0}


def load_map_arguments() -> dict:
    path = cache_root() / MAP_ARGUMENTS_CACHE_NAME
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return _empty()
    if not isinstance(raw, dict):
        return _empty()
    node_tree = raw.get("nodeTree")
    attributes = raw.get("attributes")
    node_tree = node_tree if isinstance(node_tree, list) else []
    attributes = attributes if isinstance(attributes, list) else []
    return {
        "nodeTree": node_tree,
        "attributes": attributes,
        "total": len(attributes),
    }


def save_map_arguments(data: dict) -> int:
    if not isinstance(data, dict):
        return 0
    node_tree = data.get("nodeTree")
    attributes = data.get("attributes")
    node_tree = [item for item in node_tree or [] if isinstance(item, dict)]
    attributes = [item for item in attributes or [] if isinstance(item, dict)]
    if not node_tree and not attributes:
        return 0
    path = cache_root() / MAP_ARGUMENTS_CACHE_NAME
    tmp_path = path.with_name(MAP_ARGUMENTS_CACHE_NAME + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(
            {"nodeTree": node_tree, "attributes": attributes},
            f,
            indent=2,
            ensure_ascii=False,
        )
    os.replace(tmp_path, path)
    return len(attributes)


def refresh_project_map_arguments(timeout: float = 10.0) -> int:
    from util.net.rcs4_api import Rcs4Api

    with Rcs4Api(timeout=timeout) as api:
        data = api.find_map_arguments()
    return save_map_arguments(data)