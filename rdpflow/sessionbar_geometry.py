"""连接条的纯几何计算：落点与指针命中。

负责：算控制条在会话窗口里的落点、判断指针是否落在"该显形"的区域。
不负责：任何 GTK / X11 调用 —— 那些在 sessionbar，需要 PyGObject。

为什么单独一层：这两个函数被单测覆盖，而 CI 的单测跑在不含 PyGObject 的裸
解释器上（见 ci.yml 的 test job，刻意用 setup-python 而非系统 python3）。把
纯计算放在这里、不 import gi，测试才能在裸解释器里跑；sessionbar 从本模块
import，公开名字保持不变。
"""

from __future__ import annotations

# 条本体的尺寸。做大到接近 mstsc 顶部连接栏的观感：按钮 64px、图标 32px，
# 1440p/4K 上也不用眯眼看；整条高度比按钮多一圈留白。
BAR_WIDTH = 720
BAR_HEIGHT = 92
# 条贴在会话窗口顶部内多少像素。给 BAR_MARGIN_INNER 而不是直接贴 y=0：
# 全屏会话最上面一行像素容易被远程内容自己画的界面占住，留一点缝更清楚
# 这条是"浮在会话上"的而不是远程桌面的一部分。
BAR_MARGIN_INNER = 12
# 鼠标热区高度。整条顶部这么高一条，指针进来就把条滑出来；鼠标离开条和热区
# 之后收回去。比只认条本体好用：条藏起来的时候用户得知道往哪儿悬停。
HOVER_STRIP_HEIGHT = 72


def bar_position(
    session_geometry: tuple[int, int, int, int],
) -> tuple[int, int]:
    """控制条在会话窗口里的落点 (left, top)，水平居中、贴上沿内侧。

    抽成纯函数是为了能单测：窗口比条还窄时贴左边，不让 left 跑到窗口外面。
    """
    x, y, width, _height = session_geometry
    left = x + max(0, (width - BAR_WIDTH) // 2)
    top = y + BAR_MARGIN_INNER
    return (left, top)


def pointer_over_bar(
    pointer: tuple[int, int] | None,
    session_geometry: tuple[int, int, int, int] | None,
    left: int,
    top: int,
) -> bool:
    """指针是否落在"该显形"的区域：会话窗口顶部热区，或控制条本体。

    ``pointer`` 是 root 坐标 ``(root_x, root_y)``；问不到指针或会话窗口已经
    不在了都算不在。控制条本体单独算一块，是因为它比热区高，鼠标挪到按钮上
    时不能因为离开了细热区就把它收回去。
    """
    if pointer is None or session_geometry is None:
        return False
    px, py = pointer
    x, y, width, height = session_geometry
    in_strip = (
        x <= px < x + width
        and y <= py < y + min(HOVER_STRIP_HEIGHT, height)
    )
    in_bar = (
        left <= px < left + BAR_WIDTH
        and top <= py < top + BAR_HEIGHT
    )
    return in_strip or in_bar
