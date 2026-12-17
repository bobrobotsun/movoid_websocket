#! /usr/bin/env python3
# -*- coding: utf-8 -*-
"""
# File          : listener
# Author        : Sun YiFan-Movoid
# Time          : 2024/8/3 15:09
# Description   : 
"""
import threading
import time
from typing import Dict, Optional, Callable, List, Tuple

import websocket


class OneListener:
    def __init__(self, url: str, max_history: int = 10000):
        self._url = url
        self._ws = websocket.WebSocket()
        self._thread = threading.Thread()
        self._history: List[List] = []
        self._max_history = max_history
        self._stop = False
        self._sign: Dict[str, float] = {}
        self._lock = threading.RLock()          # 保护 _history / _sign
        self._ws_lock = threading.Lock()        # 保护 _ws 的 connect/close/recv
        self.start()

    @property
    def url(self):
        return self._url

    def _thread_listen(self):
        backoff = 0.1
        while not self._stop:
            try:
                with self._ws_lock:
                    if not self._ws.connected:
                        self._ws.connect(self._url)
                    receive_text = self._ws.recv()
                backoff = 0.1  # 收到数据后重置退避
                time_now = time.time()
                with self._lock:
                    self._history.append([time_now, receive_text])
                    if len(self._history) > self._max_history:
                        # 保留最近 max_history 条
                        del self._history[: len(self._history) - self._max_history]
            except Exception:
                with self._ws_lock:
                    try:
                        if self._ws.connected:
                            self._ws.close()
                    except Exception:
                        pass
                if self._stop:
                    break
                time.sleep(backoff)
                backoff = min(backoff * 2, 5.0)  # 指数退避，上限 5s

    def sign(self, sign_name="__default__"):
        sign_name = str(sign_name)
        with self._lock:
            self._sign[sign_name] = time.time()
        self.start()

    def start(self):
        self._stop = False
        if not self._thread.is_alive():
            self._thread = threading.Thread(target=self._thread_listen, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop = True
        # 主动关闭 ws 以打断 recv() 阻塞
        with self._ws_lock:
            try:
                if self._ws.connected:
                    self._ws.close()
            except Exception:
                pass

    def _find_history_text_after_sign(self, sign=None):
        """
        获取从sign之后的所有获得信息（返回快照副本）
        """
        with self._lock:
            if sign is None or sign not in self._sign:
                re_list = [list(_) for _ in self._history]
            else:
                sign_time = self._sign[sign]
                re_list = [list(_) for _ in self._history if _[0] >= sign_time]
        return re_list

    @staticmethod
    def _build_check_function(check_function):
        if callable(check_function):
            return check_function

        def real_check_function(check_text: object) -> bool:
            return str(check_text) == str(check_function)
        return real_check_function

    def wait_until_check_pass(self, check_function, sign=None, refresh_sign=False,
                              return_time=False, check_interval=0.1, timeout=5):
        real_check_function = self._build_check_function(check_function)
        if sign is not None and refresh_sign:
            self.sign(sign)

        text_list = self._find_history_text_after_sign(sign)
        # 先查历史快照，倒序（最新优先）
        for text_one in reversed(text_list):
            if real_check_function(text_one[1]):
                return text_one if return_time else text_one[1]

        # 等待新消息
        start_time = time.time()
        text_check = len(text_list)
        while time.time() - start_time < timeout:
            loop_start_time = time.time()
            now_text_list = self._find_history_text_after_sign(sign)
            matched = None
            while text_check < len(now_text_list):
                text_one = now_text_list[text_check]
                text_check += 1
                if real_check_function(text_one[1]):
                    matched = text_one
                    break
            if matched is not None:
                return matched if return_time else matched[1]
            elapsed = time.time() - loop_start_time
            time.sleep(max(check_interval - elapsed, 0))

        return None if return_time else None

    def wait_until_check_multi_pass(self, check_function, pass_count=1, sign=None,
                                    refresh_sign=False, return_time=False,
                                    check_interval=0.1, timeout=5):
        real_check_function = self._build_check_function(check_function)
        pass_count = max(1, int(pass_count))
        if sign is not None and refresh_sign:
            self.sign(sign)

        re_pass_text_list = []
        text_list = self._find_history_text_after_sign(sign)
        # 倒序找最新，但按时间正序收集
        for text_one in reversed(text_list):
            if real_check_function(text_one[1]):
                re_pass_text_list.insert(0, text_one if return_time else text_one[1])
                if len(re_pass_text_list) >= pass_count:
                    return re_pass_text_list

        start_time = time.time()
        text_check = len(text_list)
        while time.time() - start_time < timeout:
            loop_start_time = time.time()
            now_text_list = self._find_history_text_after_sign(sign)
            while text_check < len(now_text_list):
                text_one = now_text_list[text_check]
                text_check += 1
                if real_check_function(text_one[1]):
                    re_pass_text_list.append(text_one if return_time else text_one[1])
                    if len(re_pass_text_list) >= pass_count:
                        return re_pass_text_list
            elapsed = time.time() - loop_start_time
            time.sleep(max(check_interval - elapsed, 0))

        return re_pass_text_list

    def wait_until_no_pass_text_new(self, check_function, sign=None, refresh_sign=False,
                                    no_new_time=3, check_interval=0.1, timeout=15):
        real_check_function = self._build_check_function(check_function)
        if sign is not None and refresh_sign:
            self.sign(sign)

        re_pass_text_list = []
        text_list = self._find_history_text_after_sign(sign)
        pass_time = None
        for text_one in reversed(text_list):
            if real_check_function(text_one[1]):
                re_pass_text_list.insert(0, text_one)
                pass_time = text_one[0]
                break

        if pass_time is None:
            if sign is None:
                pass_time = time.time()
            else:
                with self._lock:
                    pass_time = self._sign.get(sign, time.time())

        start_time = time.time()
        if start_time - pass_time >= no_new_time:
            return True, re_pass_text_list

        text_check = len(text_list)
        while time.time() - start_time < timeout:
            loop_start_time = time.time()
            now_text_list = self._find_history_text_after_sign(sign)
            while text_check < len(now_text_list):
                text_one = now_text_list[text_check]
                text_check += 1
                if real_check_function(text_one[1]):
                    re_pass_text_list.append(text_one)
                    pass_time = text_one[0]
            if time.time() - pass_time >= no_new_time:
                return True, re_pass_text_list
            elapsed = time.time() - loop_start_time
            time.sleep(max(check_interval - elapsed, 0))

        return False, re_pass_text_list


class WebSocketListener:
    def __init__(self):
        self._ws: Dict[str, OneListener] = {}

    @property
    def ws(self):
        return self._ws

    def start(self, url, name=None, reinit: bool = False):
        name = str(url) if name is None else str(name)
        if name in self._ws and self._ws[name].url == url and not reinit:
            self._ws[name].start()
        else:
            if name in self._ws:
                self._ws[name].stop()
            self._ws[name] = OneListener(url)

    def sign(self, name, sign):
        self._get(name).sign(sign)

    def _get(self, name) -> OneListener:
        if name not in self._ws:
            raise KeyError(f"WebSocket listener '{name}' not found")
        return self._ws[name]

    def wait_until_check_pass(self, name, check_function, sign=None, refresh_sign=False,
                              return_time=False, check_interval=0.1, timeout=5):
        """
        最多等待一定时间后，检查是否存在某段文本满足要求，总是会寻找最新的文本
        :param name: 标签名，一定要输入
        :param check_function: 检查函数，如果输入的变量没有__call__，那么就认定为全匹配文本
        :param sign: 标记，标记后的文本才会检查，输入None时会检查全文本
        :param refresh_sign: 是否立刻刷新一次sign，默认不刷新，可以保证排除sign过早标记产生的影响
        :param return_time: 返回时是否返回时间
        :param check_interval: 每次检查的最小间隔
        :param timeout: 最大的等待时间
        :return: 时间+文本，如果没有就返回None
        """
        return self._get(name).wait_until_check_pass(
            check_function=check_function, sign=sign, refresh_sign=refresh_sign,
            return_time=return_time, check_interval=check_interval, timeout=timeout)

    def stop(self, name):
        self._get(name).stop()

    def delete(self, name):
        if name in self._ws:
            self.stop(name)
            self._ws.pop(name)

    def wait_until_check_multi_pass(self, name, check_function, pass_count=1, sign=None,
                                    refresh_sign=False, return_time=False,
                                    check_interval=0.1, timeout=5):
        """
        最多等待一定时间后，检查是否存在某段文本满足要求，总是会寻找最新的文本
        :param name: 标签名，一定要输入
        :param check_function: 检查函数，如果输入的变量没有__call__，那么就认定为全匹配文本
        :param pass_count: 检查通过的数量，默认1个，如果输入其他数值，那么就会检查更多通过的情况，最小为1
        :param sign: 标记，标记后的文本才会检查，输入None时会检查全文本
        :param refresh_sign: 是否立刻刷新一次sign，默认不刷新，可以保证排除sign过早标记产生的影响
        :param return_time: 返回时是否返回时间
        :param check_interval: 每次检查的最小间隔
        :param timeout: 最大的等待时间
        :return: 查询到的[[时间,文本]]，即使不够数量，也会把已有的返回，如果没有就返回空列表
        """
        return self._get(name).wait_until_check_multi_pass(
            check_function=check_function, pass_count=pass_count, sign=sign,
            refresh_sign=refresh_sign, return_time=return_time,
            check_interval=check_interval, timeout=timeout)

    def wait_until_no_pass_text_new(self, name, check_function, sign=None,
                                    refresh_sign=False, no_new_time=3,
                                    check_interval=0.1, timeout=15):
        """
        检查是否能保持一段时间没有新满足要求的信息传入
        :param name: 标签名，一定要输入
        :param check_function: 检查函数，如果输入的变量没有__call__，那么就认定为全匹配文本
        :param sign: 标记，标记后的文本才会检查，输入None时会检查全文本
        :param refresh_sign: 是否立刻刷新一次sign，默认不刷新，可以保证排除sign过早标记产生的影响
        :param no_new_time: 没有新信息的维持时间
        :param check_interval: 每次检查的最小间隔
        :param timeout: 最大的等待时间
        :return: bool,List[List[float,str]]，是否通过，接收到的全部的信息
        """
        return self._get(name).wait_until_no_pass_text_new(
            check_function=check_function, sign=sign, refresh_sign=refresh_sign,
            no_new_time=no_new_time, check_interval=check_interval, timeout=timeout)