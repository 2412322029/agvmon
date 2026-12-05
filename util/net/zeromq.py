import logging
import os
import socket
import sys
import threading
import time
from datetime import datetime

import orjson

# import xmltodict
import zmq

from util.core.config import cfg, r
from util.core.process import pid_is_running
from util.core.realtime_keys import (
    get_robot_map,
    normalize_map,
    project_tag,
    set_robot_map,
)
from util.codec.dataparse import Robot_msg_decode
from util.net.rcms_api import RcmsApi
from util.codec.xml2json import safe_lxml_parse

logger = logging.getLogger(__name__)
msg_dict = {
    "ROBOT_STATUS": 0,
    "ROBOT_PATH": 0,
    "TRP_BLOCK_CELL": 0,
    "TASK_INFO_REQ": 0,
    "CHARGE_INFO": 0,
    "BLOCK_CELL": 0,
    "VALID_ROBOT_NUM": 0,
}


class ZeroMQSubscriber:
    """ZeroMQ消息订阅者类"""

    def __init__(self, ip, port, message_port, use_ssl=False, ssl_verify=False):
        """初始化订阅者"""
        try:
            self.ip = ip
            self.port = port
            self.message_port = message_port
            self.use_ssl = use_ssl
            self.ssl_verify = ssl_verify

            # 创建ZeroMQ上下文
            self.context = zmq.Context()
            # 创建SUB类型的套接字
            self.socket = self.context.socket(zmq.SUB)
            # 设置接收超时（可选）
            self.socket.setsockopt(zmq.RCVTIMEO, 5000)  # 5秒超时
            
            # 处理SSL连接
            if self.use_ssl:
                try:
                    # 尝试使用tcps协议连接
                    self.socket.connect(f"tcps://{self.ip}:{self.message_port}")
                    logger.info(f"已尝试连接到消息服务器: tcps://{self.ip}:{self.message_port}")
                except zmq.ZMQError as e:
                    if "Protocol not supported" in str(e):
                        # 如果不支持SSL协议，回退到普通tcp连接
                        logger.warning(f"SSL协议不支持，回退到普通TCP连接: {e}")
                        self.socket.connect(f"udp://{self.ip}:{self.message_port}")
                        logger.info(f"已尝试连接到消息服务器: udp://{self.ip}:{self.message_port}")
                    else:
                        # 其他错误继续抛出
                        raise
            else:
                # 连接到消息端口（使用tcp协议）
                self.socket.connect(f"tcp://{self.ip}:{self.message_port}")
                logger.info(f"已尝试连接到消息服务器: tcp://{self.ip}:{self.message_port}")
        except zmq.ZMQError as e:
            logger.error(f"ZeroMQ初始化错误: {e}")
            raise
        except Exception as e:
            logger.error(f"订阅者初始化错误: {e}")
            raise

    def subscribe(self, topic=b""):
        """设置订阅主题
        topic: 订阅主题，默认订阅所有主题(b"")
        """
        try:
            # topic = b"\x02\x00\x00\x00\xb2\x02"
            self.socket.setsockopt(
                zmq.SUBSCRIBE,
                bytes(topic),
            )
            self.socket.setsockopt(zmq.CONFLATE, 1)
            self.socket.setsockopt(zmq.RCVHWM, 1)
            # self.socket.setsockopt(zmq.TCp,1)
            self.socket.setsockopt(zmq.RCVTIMEO, 200)
            logger.info(f"已订阅主题: {topic}")
        except zmq.ZMQError as e:
            logger.error(f"订阅主题错误: {e}")
            raise

    def receive_message(self):
        """接收单条消息

        Returns:
            tuple: message - 消息内容
        """
        try:
            message = self.socket.recv()
            # print(message[:72])
            # self.close()
            content = message[72:][:-3].decode("utf-8")
            return content
        except zmq.ZMQError as e:
            if e.errno == zmq.EAGAIN:  # 超时
                logger.debug("消息接收超时")
                return None
            logger.error(f"接收消息错误: {e}")
            raise
        except Exception as e:
            logger.error(f"消息处理错误: {e}")
            raise

    def run(self, callback=None, interval=0.01, stop_event=None):
        """运行订阅者主循环

        Args:
            topic: 订阅主题
            callback: 消息处理回调函数，接收(topic, content)作为参数
            stop_event: 停止事件对象，用于控制线程退出
        """
        self.subscribe()
        logger.info("ZeroMQ订阅者已启动，等待消息...")

        try:
            print(" | ".join(msg_dict.keys()))
            while not (stop_event and stop_event.is_set()):
                content = self.receive_message()
                print(content)
                if content is not None:
                    content = safe_lxml_parse(xml_string=content)
                    if callback:
                        msg_type, j = Robot_msg_decode.parse(content)
                        # print(msg_type)
                        callback(msg_type, j)
                if interval:
                    time.sleep(interval)
        except KeyboardInterrupt:
            logger.info("订阅者已停止")
        except Exception as e:
            logger.error(f"订阅者运行错误: {e}")
        finally:
            self.close()

    def close(self):
        """关闭订阅者连接"""
        try:
            self.socket.close()
            self.context.term()
            logger.info("订阅者连接已关闭")
        except zmq.ZMQError as e:
            logger.error(f"关闭连接错误: {e}")
        except Exception as e:
            logger.error(f"关闭订阅者错误: {e}")


def _content_map(content) -> str:
    """从 ZeroMQ 消息内容里提取地图代码，取不到时回退默认地图。"""
    if not isinstance(content, dict):
        return ""
    for key in ("map_code", "mapCode", "map"):
        value = content.get(key)
        if value:
            return str(value)
    robot = content.get("Robot")
    if isinstance(robot, dict):
        for key in ("map_code", "mapCode", "map"):
            value = robot.get(key)
            if value:
                return str(value)
    return ""


def Map_info_update(
    api: RcmsApi, interval: float = 0.001, show_count: bool = True
):
    """更新地图信息"""
    # Check if another instance is already running
    rdstag = project_tag()
    program_info_key = f"{rdstag}:program_info"

    # 创建停止事件
    stop_event = threading.Event()

    try:
        existing_info = r.get(program_info_key)
        if existing_info:
            existing_info = orjson.loads(existing_info)
            existing_pid = existing_info.get("pid")
            if existing_pid and pid_is_running(existing_pid):
                logger.info(
                    f"已存在运行中的实例（source={existing_info.get('source', 'zeromq')}），"
                    f"PID: {existing_pid}"
                )
                sys.exit(0)
            # 旧进程已退出，清理僵尸 program_info 后继续启动
            r.delete(program_info_key)
            logger.warning(f"清理僵尸 program_info（PID: {existing_pid}）")

        # Record program start time
        start_time = datetime.now()
        pid = os.getpid()

        if not api.rcsdata:
            logger.warning("rcs数据为空 重新构建缓存")
            api = RcmsApi()
            # 实时进程只需要 RCS 列表，不需要完整拓扑地图
            api.build_from_cache(include_map=False)

        rdstag = project_tag()
        message_count = 0

        # 创建一个线程定期将程序信息写入Redis

        def update_program_info():
            while not stop_event.is_set():
                try:
                    program_info = {
                        "pid": pid,
                        "source": "zeromq",
                        "hostname": socket.gethostname(),
                        "start_time": start_time.strftime("%Y-%m-%d %H:%M:%S"),
                        "last_update": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "msg_dict": msg_dict.copy(),  # 复制当前的msg_dict
                    }
                    # 将程序信息写入Redis
                    r.set(
                        program_info_key,
                        orjson.dumps(program_info),
                        ex=3,
                    )
                    time.sleep(2)  # 每2秒更新一次
                except Exception as e:
                    logger.error(f"更新程序信息到Redis时出错: {e}")
                    time.sleep(2)  # 出错时也等待2秒再重试

        # 启动定期更新程序信息的线程
        info_thread = threading.Thread(target=update_program_info, daemon=True)
        info_thread.start()

        def message_callback(msg_type, content):
            nonlocal message_count
            message_count += 1
            if show_count:
                print(
                    f"{msg_dict.values()}{message_count} \r",
                    end="",
                    flush=True,
                )
            count = msg_dict.get(msg_type, 0)
            msg_dict.update({msg_type: count + 1})
            map_code = normalize_map(_content_map(content))
            if msg_type == "ROBOT_STATUS":
                rid = str(content.get("RobotId", "-1"))
                previous_map = get_robot_map(rid, rdstag)
                if previous_map and previous_map != map_code:
                    r.hdel(f"{rdstag}:{previous_map}:ROBOT_STATUS", rid)
                r.hset(
                    f"{rdstag}:{map_code}:{msg_type}",
                    key=rid,
                    value=orjson.dumps(content),
                )
                set_robot_map(rid, map_code, rdstag)
            elif msg_type == "ROBOT_PATH" or msg_type == "TRP_BLOCK_CELL":
                rid = content.get("RobotId", "-1")
                r.set(
                    f"{rdstag}:{map_code}:{msg_type}:{rid}",
                    value=orjson.dumps(content),
                    ex=5,
                )  # , ex=5
            elif msg_type == "TASK_INFO_REQ":
                rid = content.get("RobotId", "-1")
                r.set(
                    f"{rdstag}:{map_code}:{msg_type}:{rid}",
                    value=orjson.dumps(content),
                    ex=2,
                )  # , ex=5
            elif msg_type == "BLOCK_CELL" or msg_type == "VALID_ROBOT_NUM":
                r.set(f"{rdstag}:{map_code}:{msg_type}", value=orjson.dumps(content))
            elif msg_type == "CHARGE_INFO":
                r.set(f"{rdstag}:{msg_type}", value=orjson.dumps(content))
            # elif msg_type == "TASK_INFO_REQ":
            #     r.hset(f"{rdstag}:{msg_type}", key=content.get("@ReqCode"), value=json.dumps(content), ex=60*5)
        logger.info(f"zeromq 数量: {len(api.rcsdata)}")
        threads = []
        seen = set()
        for rd in api.rcsdata:
            ZERO_MQ_IP =rd.get("ip")
            ZERO_MQ_CTRL_PORT = rd.get("zeroMqCtrlPort")
            ZERO_MQ_MESSAGE_PORT = rd.get("zeroMqMessagePort")

            key = (ZERO_MQ_IP, ZERO_MQ_CTRL_PORT, ZERO_MQ_MESSAGE_PORT)
            if key in seen:
                logger.warning(f"重复zeromq: {key}")
                continue
            seen.add(key)

            # 检查是否需要使用SSL连接（这里可以根据实际情况调整判断逻辑）
            # 例如，根据端口号或其他配置信息来判断
            use_ssl = False
            # 这里可以添加逻辑来判断是否需要使用SSL，例如：
            # use_ssl = rd.get('useSsl', False) or ZERO_MQ_MESSAGE_PORT in [8883, 8443]
            
            subscriber = ZeroMQSubscriber(
                ZERO_MQ_IP, ZERO_MQ_CTRL_PORT, ZERO_MQ_MESSAGE_PORT,
                use_ssl=use_ssl, ssl_verify=False  # 不安全的SSL连接
            )
            t = threading.Thread(target=subscriber.run, args=(message_callback, interval, stop_event))
            t.daemon = True
            t.start()
            threads.append(t)

        # 等待用户输入中断
        try:
            while not stop_event.is_set():
                time.sleep(0.1)
        except KeyboardInterrupt:
            logger.info("收到中断信号，正在停止所有线程...")
            stop_event.set()

        # 等待所有线程结束
        for t in threads:
            t.join(timeout=1.0)  # 1秒超时，防止线程卡住
    except Exception as e:
        import traceback

        traceback.print_exc()
        logger.error(f"主程序错误: {e}")
        sys.exit(1)


def removekey():
    rdstag = project_tag()
    keys_to_delete = []
    for key in r.scan_iter(match=f"{rdstag}:*"):
        keys_to_delete.append(key)
        r.delete(*keys_to_delete)


def show_loading_bar(bar_length=30, slider_width=5, speed=0.08, stop_event=None):
    """显示无线流动加载进度条

    Args:
        bar_length: 进度条总长度
        slider_width: 流动滑块宽度
        speed: 滑块移动速度（秒）
        stop_event: 停止事件对象，用于控制加载条停止
    """
    position = 0
    direction = 1
    try:
        while not (stop_event and stop_event.is_set()):
            # 创建流动进度条字符串
            left = "░" * position
            slider = "█" * slider_width
            right = "░" * (bar_length - position - slider_width)
            bar = left + slider + right
            # 打印进度条
            print(f"|{bar}|\r", end="", flush=True)
            # 更新滑块位置
            position += direction
            # 当滑块到达边界时改变方向
            if position + slider_width >= bar_length:
                direction = -1
                position = bar_length - slider_width
            elif position <= 0:
                direction = 1
                position = 0
            time.sleep(speed)
        # 清除加载条
        if stop_event and stop_event.is_set():
            print(" " * (bar_length + 2) + "\r", end="", flush=True)
    except KeyboardInterrupt:
        print("\n已取消")


if __name__ == "__main__":
    show_loading_bar()
