"""进程内防护：并发闸门 + 按 IP 的计数。

这不是安全边界，是防误用的保险丝。两点限制必须写在前面，免得以后高估它：

1. 线程在 accept 之后就已经创建了，闸门限制的是「同时处理」，不是「同时连接」。
   真正的连接级防护只能放在平台或反向代理，`http.server` 做不到。
2. 客户端 IP 取自 `X-Forwarded-For` 首段，可以伪造。所以计数只是礼貌控制；
   被伪造时兜底的是并发闸门——32 个槽拿不到就 503，不会把线程堆到内存耗尽。
"""

from __future__ import annotations

import threading
import time

SLOTS = 32  # ≤10 人的场景，3 倍余量；再多也只是把 503 推迟
SLOT_WAIT = 1.0  # 拿不到就快速失败，不排队——排队只会把延迟叠成雪崩
HITS_MAX = 512  # IP 表上限；满了先清过窗的，仍满则挤掉最早开窗的那条

_SLOTS = threading.BoundedSemaphore(SLOTS)
_LOCK = threading.Lock()
_HITS: dict[str, tuple[float, int]] = {}


def acquire() -> bool:
    """占一个并发槽。拿不到返回 False，由调用方回 503。"""
    return _SLOTS.acquire(timeout=SLOT_WAIT)


def release() -> None:
    _SLOTS.release()


def allow(ip: str, limit: int, window: float) -> bool:
    """固定窗口计数：`window` 秒内同一 IP 最多 `limit` 次。

    表满时先清已过窗的记录，仍满就拒绝这个新 IP，不整表清空。整清会把所有人的
    窗口一起归零：客户端 IP 取自可伪造的 XFF，任何人构造 512 个不同 IP 各打一次，
    就能让正在被限流的人重新开始计数——那等于限流不存在。
    """
    now = time.monotonic()
    with _LOCK:
        start, n = _HITS.get(ip, (now, 0))
        if now - start >= window:
            start, n = now, 0
        n += 1
        if ip not in _HITS and len(_HITS) >= HITS_MAX:
            # 先清已经过窗的记录——它们本来就不该再被计数。
            now_ = time.monotonic()
            stale = [k for k, (s, _) in _HITS.items() if now_ - s >= window]
            for k in stale:
                del _HITS[k]
            if len(_HITS) >= HITS_MAX:
                # 仍满就挤掉开窗最早的那条，而不是拒绝这个新 IP。
                # 不能整表清空：那会把所有人的窗口一起归零，构造 512 个不同 IP
                # 各打一次就能让正在被限流的人重新计数。也不能一律拒绝新 IP：
                # 表里全是有效记录时，新用户会被无差别挡 503，而它恰恰是正常流量。
                # 挤掉最早开窗的那条，代价最小——它的窗口本来就快过期了。
                _HITS.pop(min(_HITS, key=lambda k: _HITS[k][0]), None)
        _HITS[ip] = (start, n)
        return n <= limit
