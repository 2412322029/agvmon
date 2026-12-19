import json
import logging

import httpx

from util.core.config import cfg
from util.core.projects import cache_root
from util.net.rcs4_api import Rcs4Api, build_sharemap_from_rcs4

# 旧 3.x XML 解析（lxml）和地图图片生成（Pillow）只在对应功能使用时才导入，
# 避免 Web 服务启动就加载这两套较大的依赖。

logger = logging.getLogger(__name__)


class RcmsApi:
    def __init__(
        self,
        host: str = cfg.get("rcms.host") or cfg.get("rcms.rcms_rest_api"),
    ):
        self.host = host
        # RCS 4.x 查询客户端（Portal 统一登录 + /rcs/rcms/web、/rcs/rtas/web）
        self.api4 = Rcs4Api(
            host=self.host,
            username=cfg.get("rcms.username"),
            password=cfg.get("rcms.password"),
        )
        self.base_url = f"{self.host}/rcms/services/rest/clientService"
        self.user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
        self.client = httpx.Client(
            headers={"Content-Type": "application/json", "User-Agent": self.user_agent}, verify=False
        )
        self.rcsdata = {}
        self.rabbitmqdata = {}
        self.mapdata = {}
        self.sharemapdata = ""
        self.sharemapdata_dict = {}
        self.maplinedata = {}
        self.maplist = None
        self.alarmtype = {}
        self.amrstatus = []
        self.devicelist = {}
        self.displaytype = {}

    @property
    def current_cache_path(self):
        """当前项目的缓存目录（扁平结构，跟随项目切换）。"""
        return cache_root()

    def cache_data(self):
        """
        持久化数据到文件
        """

        p = self.current_cache_path
        if not p.exists():
            p.mkdir()
        for k in [
            "alarmtype",
            "amrstatus",
            "devicelist",
            "displaytype",
            "rabbitmqdata",
            "rcsdata",
            "maplist",
            "mapdata",
            "sharemapdata_dict",
        ]:
            with open(p / f"{k}.json", "w", encoding="utf-8") as f:
                json.dump(self.__dict__[k], f, indent=2, ensure_ascii=False)
        # 4.x 的 sharemapdata 是 MapRetCfg 字典；3.x 旧缓存是 XML 字符串
        if isinstance(self.sharemapdata, str):
            with open(p / "sharemapdata.xml", "w", encoding="utf-8") as f:
                f.write(self.sharemapdata)
        else:
            with open(p / "sharemapdata.json", "w", encoding="utf-8") as f:
                json.dump(self.sharemapdata, f, indent=2, ensure_ascii=False)
        logger.info(f"数据已持久化到 {p}")

    def close(self):
        """关闭httpx客户端"""
        self.client.close()
        try:
            self.api4.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def find_device_list_by_elc_map_code(self, elc_map_code: str):
        """
        根据电子地图代码查找设备列表（RCS 4.x 移动机器人列表）
        :param elc_map_code: 电子地图代码
        :return: 设备列表
        """
        method = "findDeviceListByElcMapCode"
        amrs = self.api4.find_amr_list(map_code=elc_map_code)
        self.devicelist = [
            {
                "code": item.get("amrCode"),
                "name": item.get("amrName") or item.get("amrCode"),
                "typeCode": item.get("typeCode"),
                "typeName": item.get("typeName"),
                "mapCode": item.get("currentMapCode") or item.get("mapCode"),
                "status": item.get("status"),
                "statusText": item.get("statusText"),
                "ip": item.get("ip"),
                "amrCategory": item.get("amrCategory"),
            }
            for item in amrs
        ]
        return method, ""

    def find_map_list_by_rcs_code(self, rcs_code: str):
        """
        查找地图列表（RCS 4.x 地图为全局列表，rcs_code 仅保留签名兼容）
        :param rcs_code: RCS代码
        :return: 地图列表
        """
        method = "findMapListByRcsCode"
        maps = self.api4.find_map_list()
        self.maplist = [
            {"code": code, "name": name} for code, name in sorted(maps.items())
        ]
        return method, ""

    def find_remove_agv(self, map_code: str):
        """
        查找排除AGV列表。

        RCS 4.x 的排除状态不在 amr/page 返回，保持空列表避免误报。
        """
        return []

    def find_all_rcs_list(self):
        """
        查找所有RCS列表（RCS 4.x client/getRcsInfo）
        :return: RCS列表
        """
        method = "findAllRcsList"
        self.rcsdata = [
            {
                "code": item.get("rcsName") or item.get("rcsIp"),
                "name": item.get("rcsName"),
                "ip": item.get("rcsVip") or item.get("rcsIp"),
                # 4.x 实时数据统一走 EXMQ，ZeroMQ 端口不再由接口返回
                "zeroMqCtrlPort": item.get("zeroMqCtrlPort"),
                "zeroMqMessagePort": item.get("zeroMqMessagePort"),
            }
            for item in self.api4.find_rcs_list()
        ]
        return method, ""

    def find_display_biz_ele_typ(self):
        """
        查找地图元素类型（RCS 4.x mapEleConf/findAllMapElement）
        :return: 业务元素类型列表
        """
        method = "findDisplayBizEleTyp"
        elements = self.api4.find_map_elements()
        self.displaytype = [
            {"code": code, "name": name} for code, name in sorted(elements.items())
        ]
        return method, ""

    def find_alarm_typ_list(self):
        """
        查找报警类型列表（RCS 4.x alarmLog/alarmTypeTree）
        :return: 报警类型列表
        """
        method = "findAlarmTypList"
        types = self.api4.find_alarm_type_names()
        self.alarmtype = [
            {"code": code, "name": name} for code, name in sorted(types.items())
        ]
        return method, ""

    def find_map_arguments(self):
        """
        查找地图参数（RCS 4.x mapArguments），写入当前项目缓存
        """
        method = "findMapArguments"
        from util.codec.map_arguments import save_map_arguments

        save_map_arguments(self.api4.find_map_arguments())
        return method, ""

    def find_amr_status_defs(self):
        """
        查找 AMR 状态映射表（RCS 4.x amrStatus/page），写入当前项目缓存
        """
        method = "findAmrStatusDefs"
        from util.codec.dataparse import save_project_amr_status_defs

        self.amrstatus = self.api4.find_amr_status_defs()
        save_project_amr_status_defs(self.amrstatus)
        return method, ""

    def get_map_data_info(self, map_code: str):
        """
        获取地图数据信息（RCS 4.x elcMap/mapInfo）
        :param map_code: 地图代码
        :return: 地图数据信息
        """
        method = "getMapDataInfo"
        self.mapdata = self.api4.get_map_info(map_code)
        return method, ""

    def get_line_info(self, map_code: str):
        """RCS 4.x 地图线段已包含在 exportContent 的 edgeList 中。"""
        method = "findByElcMapCode"
        self.maplinedata = ""
        return method, ""

    def get_share_map_data_info(
        self, map_code: str, typen: int = 1, keep_dict: bool = True
    ):
        """
        获取共享地图数据信息（RCS 4.x elcMap/exportContent）

        与 3.x 不同，4.x 返回的是拓扑 JSON（mapInfo/pointList/edgeList/areaList）。
        ``sharemapdata`` 保存为旧 MapComponent 可用的区域结构，
        ``sharemapdata_dict`` 保存完整 4.x JSON，供拓扑页/缓存使用。

        ``keep_dict=False`` 时只保留轻量的 ``sharemapdata``，避免把完整
        拓扑 JSON 常驻在 Web 进程里（几十 MB）。
        """
        method = "getShareMapInfoByMapCode"
        content = self.api4.export_map_content(map_code)
        if keep_dict:
            self.sharemapdata_dict = content
        self.sharemapdata = build_sharemap_from_rcs4(content)
        return method, ""

    def get_rabbit_mq_param(self):
        """
        获取消息队列参数。

        RCS 4.x 使用 EXMQ(MQTT)，参数在 config.toml 的 [EXMQ] 中，
        不再通过 RCMS 接口下发，这里返回空结构保持旧接口兼容。
        """
        method = "getRabbitMqParam"
        self.rabbitmqdata = {}
        return method, ""

    def auto_set_dynamic_cfg(self):
        """
        自动设置动态配置，按照API依赖关系调用（RCS 4.x 只读查询）
        """
        logger.info("开始自动设置动态配置（RCS 4.x）...")

        # 1. 获取所有 RCS 列表
        logger.info("1. 获取所有RCS列表...")
        self.find_all_rcs_list()

        # 2. 获取地图列表（4.x 地图为全局列表）
        logger.info("2. 获取地图列表...")
        self.find_map_list_by_rcs_code("")

        if isinstance(self.maplist, dict):
            self.maplist = [self.maplist]

        if not self.maplist:
            logger.warning("RCS 4.x 地图列表为空，跳过地图相关数据")
        else:
            map_code = cfg.get("rcms.map_code") or self.maplist[0].get("code", "")
            logger.info(f"   使用地图代码: {map_code}")

            logger.info("3. 根据地图代码获取设备列表...")
            self.find_device_list_by_elc_map_code(map_code)

            logger.info("4. 获取地图数据信息...")
            self.get_map_data_info(map_code)

            logger.info("5. 获取共享地图数据信息...")
            self.get_share_map_data_info(map_code)

        logger.info("6. 获取显示业务元素类型...")
        self.find_display_biz_ele_typ()

        logger.info("7. 获取报警类型列表...")
        self.find_alarm_typ_list()

        logger.info("8. 获取 AMR 状态映射...")
        try:
            self.find_amr_status_defs()
        except Exception as exc:
            logger.warning("获取 AMR 状态映射失败，继续使用默认映射: %s", exc)

        logger.info("9. 获取地图参数...")
        try:
            self.find_map_arguments()
        except Exception as exc:
            logger.warning("获取地图参数失败，属性显示继续使用内置字段名: %s", exc)

        logger.info("10. 获取消息队列参数（4.x 使用 EXMQ）...")
        self.get_rabbit_mq_param()

        logger.info("自动设置动态配置完成！")

    def build_from_raw(self):
        """
        从原始数据构建API对象 并且缓存
        cache_data()
        """
        self.auto_set_dynamic_cfg()
        self.cache_data()

    def build_from_cache(self, include_map: bool = True):
        """从缓存数据构建 API 对象。

        ``include_map=False`` 时只加载机器人/地图列表等轻量缓存，跳过
        ``sharemapdata_dict.json``（完整拓扑 JSON，解析后常占几十 MB）。
        地图数据由 :meth:`load_map_from_cache` 在真正需要时按需加载。
        """
        retmsg = []
        # logger.info(f"从缓存目录 {self.current_cache_path} 加载数据...")
        fields = [
            "rcsdata",
            "maplist",
            "devicelist",
            "displaytype",
            "alarmtype",
            "rabbitmqdata",
            "mapdata",
        ]
        if include_map:
            fields.append("sharemapdata_dict")
        for d in fields:
            file_path = self.current_cache_path / f"{d}.json"
            if not file_path.exists():
                # logger.warning(f"缓存文件不存在: {file_path}")
                retmsg.append(f"缓存文件不存在: {file_path}")
                continue

            with open(file_path, "r", encoding="utf-8") as f:
                setattr(self, d, json.load(f))

        if include_map:
            retmsg.extend(self.load_map_from_cache(load_dict=True))
        # logger.info("从缓存数据构建API对象完成！")
        return retmsg

    def load_map_from_cache(self, load_dict: bool = False) -> list[str]:
        """按需加载地图缓存（4.x JSON / 3.x XML），返回缺失提示。

        ``load_dict=True`` 时会额外加载完整拓扑 JSON；普通页面只需要
        MapRetCfg，保持 False 可以避免常驻几十 MB 的解析结果。
        """
        retmsg = []
        sharemap_json = self.current_cache_path / "sharemapdata.json"
        map_data_path = self.current_cache_path / "sharemapdata.xml"
        if not self.sharemapdata:
            if sharemap_json.exists():
                with open(sharemap_json, "r", encoding="utf-8") as f:
                    self.sharemapdata = json.load(f)
            elif map_data_path.exists():
                with open(map_data_path, "r", encoding="utf-8") as f:
                    self.sharemapdata = f.read()
            else:
                logger.warning(
                    f"地图数据缓存文件不存在: {sharemap_json} / {map_data_path}"
                )
                retmsg.append(
                    f"地图数据缓存文件不存在: {sharemap_json} / {map_data_path}"
                )

        if load_dict and not self.sharemapdata_dict:
            dict_json = self.current_cache_path / "sharemapdata_dict.json"
            if dict_json.exists():
                with open(dict_json, "r", encoding="utf-8") as f:
                    self.sharemapdata_dict = json.load(f)
            elif isinstance(self.sharemapdata, str) and self.sharemapdata:
                from util.codec.xml2json import safe_lxml_parse

                self.sharemapdata_dict = safe_lxml_parse(xml_string=self.sharemapdata)
        return retmsg

    def genmapimage(self):
        """
        生成地图图片（仅支持 3.x XML 共享地图）
        """
        if not isinstance(self.sharemapdata, str):
            logger.warning("RCS 4.x 地图为拓扑 JSON，暂不支持生成 3.x 风格地图图片")
            return
        from util.codec.dataparse import generate_map_image, parse_ShareMapInfo

        try:
            # Parse the XML content
            json_result = parse_ShareMapInfo(self.sharemapdata)
            logger.info("Parse successful!")

            # Generate and save both PNG and SVG images
            logger.info("Generating map images...")

            # Generate PNG image
            map_image = generate_map_image(
                json_result, desired_width=1600, show_labels=True
            )
            png_path = self.current_cache_path / "map_image.png"
            map_image.save(png_path)
            logger.info(f"PNG image saved to {png_path}")
            logger.info(
                f"PNG dimensions: {map_image.size[0]} x {map_image.size[1]} pixels"
            )

            # Generate SVG image
            svg_path = self.current_cache_path / "map_image.svg"
            map_image = generate_map_image(
                json_result,
                desired_width=1600,
                show_labels=True,
                export_svg=True,
                svg_filename=svg_path,
            )

        except Exception as e:
            logger.error(f"Error: {e}")
            import traceback

            traceback.print_exc()


if __name__ == "__main__":
    api = RcmsApi()
    api.build_from_raw()

    # api.build_from_cache()
    api.genmapimage()
