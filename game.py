"""五子棋（替换原 52 周奋斗）。

机器方走棋用第三方库 pygomoku（纯 Python 的 AlphaBeta 启发式剪枝）。
pygomoku 顶层 __init__ 依赖 pygame（本站用不到），这里按子模块导入绕过：
构造一个 stub 包命名空间后 import score 与 board 各模块，不改库代码。
棋盘按不可变风格使用：每步落子前 dataclasses.replace 复制一份。

Flask 会话是 JSON 序列化的，棋盘对象（dataclass + StrEnum）存不进去，
所以会话里只存纯 JSON 状态（size/moves/first/winner 等），
每次请求用 moves 重放出 pygomoku 棋盘对象。

约定：空格 `-`，用户方 `0`（Player.MIN），机器方 `x`（Player.MAX）。
先手随机决定。棋盘大小由用户填入浏览器测出的字符容纳上限（8-25）。"""

import dataclasses
import random
import sys
import types

from flask import Blueprint, redirect, render_template, request, session

from helpers import msg_page

bp = Blueprint("game", __name__)

STATE_KEY = "gomoku"
MIN_SIZE, MAX_SIZE = 8, 25
AI_DEPTH = 2            # AlphaBetaHeuristic 搜索深度；15x15 单步约 1.6s


def _init_pygomoku():
    """按子模块导入 pygomoku，绕过其顶层 __init__（pygame 依赖）。"""
    import importlib.util
    try:
        import pygomoku.score  # noqa: F401
    except Exception:
        spec = importlib.util.find_spec("pygomoku")
        stub = types.ModuleType("pygomoku")
        stub.__path__ = list(spec.submodule_search_locations)
        sys.modules["pygomoku"] = stub
    import pygomoku.score as score
    import pygomoku.board.abstract as abstract       # noqa: F401
    import pygomoku.board.minmax as minmax           # noqa: F401
    import pygomoku.board.alpha as alpha             # noqa: F401
    import pygomoku.board.heuristic as heuristic
    return score, heuristic


_score, _heuristic = _init_pygomoku()
Player = _score.Player
AlphaBetaHeuristic = _heuristic.AlphaBetaHeuristic


def replay(size, moves, first):
    """从落子序列重建棋盘（不可变风格：place 复制棋盘）。
    moves 按落子方交替交替还原：第 0 手归先手方（0=用户/MIN，1=机器/MAX），
    之后双方轮流。"""
    board = AlphaBetaHeuristic(grid_size=size, max_depth=AI_DEPTH)
    first_is_machine = (first == "machine")
    for i, (r, c) in enumerate(moves):
        expected = (Player.MAX if (i % 2 == 0) == first_is_machine
                    else Player.MIN)
        nb = dataclasses.replace(
            board, board=dict(board.board), next_player=expected)
        if not nb.make_move(r, c):
            break
        board = nb
    return board


def place(board, row, col):
    """不可变落子：复制棋盘后落子，返回新棋盘；非法返回 None。"""
    nb = dataclasses.replace(board, board=dict(board.board))
    return nb if nb.make_move(row, col) else None


def ai_step(board):
    """机器走一步。返回 (新棋盘, 落子坐标)；棋盘满返回 (None, None)。"""
    tmp = dataclasses.replace(board, board=dict(board.board))
    mv = tmp.calculate_next_move()
    if not mv or mv[0] < 0:
        return None, None
    return place(board, *mv), mv


def symbol(v):
    """pygomoku 棋子 → 页面符号。"""
    if v == Player.MIN:
        return "0"
    if v == Player.MAX:
        return "x"
    return "-"


def last_machine_move(moves, first):
    """落子序列中机器最近的一手；没有则返回 None。"""
    first_is_machine = (first == "machine")
    for i in range(len(moves) - 1, -1, -1):
        if (i % 2 == 0) == first_is_machine:
            return moves[i]
    return None


def _check_end(board, r, c):
    """落子后判终局。返回 None/'user'/'machine'/'draw'。"""
    w = board.check_winner(r, c)
    if w == Player.MIN:
        return "user"
    if w == Player.MAX:
        return "machine"
    if all(v != Player.EMPTY for v in board.board.values()):
        return "draw"
    return None


@bp.route("/game")
def index():
    state = session.get(STATE_KEY)
    if state and request.args.get("new") == "1":
        state = None
        session.pop(STATE_KEY, None)
    if not state:
        try:
            size = int(request.args.get("size") or 0)
        except ValueError:
            size = 0
        if not (MIN_SIZE <= size <= MAX_SIZE):
            return render_template("game/index.html", st=None, size=None,
                                   min_size=MIN_SIZE, grid=None, board=None,
                                   machine_last=None)
        first = "machine" if random.random() < 0.5 else "user"
        moves = []
        if first == "machine":
            c = size // 2
            board = place(replay(size, moves, first), c, c)
            moves = [(c, c)]
        state = {"size": size, "first": first, "moves": moves,
                 "over": False, "winner": "", "last": moves[-1] if moves else None}
        session[STATE_KEY] = state
        return redirect("/game")
    size = state["size"]
    board = replay(size, state["moves"], state["first"])
    grid = [[symbol(board.board.get((r, c), Player.EMPTY))
             for c in range(size)] for r in range(size)]
    return render_template("game/index.html", st=state, size=size,
                           min_size=MIN_SIZE, grid=grid, board=board,
                           machine_last=last_machine_move(state["moves"],
                                                          state["first"]))


@bp.route("/game/start", methods=["POST"])
def start():
    try:
        size = int(request.form.get("size") or 0)
    except ValueError:
        size = 0
    if not (MIN_SIZE <= size <= MAX_SIZE):
        return msg_page("无法开始",
                        ["屏幕容宽上限决定最大棋盘大小：棋盘大小须在 %d-%d 之间"
                         "（请先在 /test/width 测出浏览器一行能容纳的字符数）。"
                         % (MIN_SIZE, MAX_SIZE)],
                        back="/game")
    session.pop(STATE_KEY, None)
    return redirect("/game?size=%d" % size)


@bp.route("/game/play")
def play():
    state = session.get(STATE_KEY)
    if not state or state.get("over"):
        return redirect("/game")
    try:
        r = int(request.args.get("r", -1))
        c = int(request.args.get("c", -1))
    except ValueError:
        return redirect("/game")
    size = state["size"]
    board = replay(size, state["moves"], state["first"])
    nb = place(board, r, c)
    if nb is None:
        return redirect("/game")
    state["moves"] = state["moves"] + [(r, c)]
    state["last"] = (r, c)
    end = _check_end(nb, r, c)
    if end:
        state.update(over=True, winner=end)
        session[STATE_KEY] = state
        return redirect("/game")
    mb, mv = ai_step(nb)
    if mb is None:
        state.update(over=True, winner="draw")
        session[STATE_KEY] = state
        return redirect("/game")
    state["moves"] = state["moves"] + [mv]
    state["last"] = mv
    end = _check_end(mb, mv[0], mv[1])
    if end:
        state.update(over=True, winner=end)
    session[STATE_KEY] = state
    return redirect("/game")
