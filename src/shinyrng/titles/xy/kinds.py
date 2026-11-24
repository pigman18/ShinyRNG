"""
kinds.py - 按「这只宝可梦从哪来」分类。

Gen6 里不同来源的宝可梦，生成流程完全一样（见 generate.py），
差别只在外围这几个开关：

    类型           同步判定          保底个体   特性取法
    gift 礼物      必定同步（不空转）  无        定点式
    static 定点    按队伍首位判定     3 项 31   定点式
    wild 野生      按队伍首位判定     无        可带隐藏特性

所以这里不写算法，只写「每个类型的默认参数」，再配一个注册表。
新增类型 = 加一个 Kind 子类 + 加进 _ALL，CLI / 面板 / 搜索会自动认。

将来要接的（还没验证，先别用）：
    egg    蛋（孵化）：个体从父母继承，要另走一套 IV 继承逻辑
    fossil 化石：其实是 gift 的一个特例，只是不能同步
"""

from dataclasses import dataclass
from typing import Optional

from .generate import generate
from . import search


# ---------------------------------------------------------------- 用户选项
#
# 这是「一次查询的可调项」，和类型默认值分开：
# 类型决定下限，选项做覆盖。iv3=None 表示「听类型的」。

@dataclass
class Options:
    shiny_charm: bool = False        # 有闪耀护符
    sync_nature: Optional[int] = None  # 同步性格 0..24
    gender_ratio: int = 254          # 0..254，254 = 无性别 / 固定
    fixed_ability: int = 0           # 0 = 随机，1 / 2 = 指定
    fixed_gender: int = 0            # 0 = 按比例，1 / 2 = 指定
    shiny_locked: bool = False       # 锁闪（Xerneas 等）
    iv3: Optional[bool] = None       # None = 用类型默认
    ha: bool = False                 # 野生：启用隐藏特性判定

    @classmethod
    def from_dict(cls, kw):
        return cls(**{k: v for k, v in kw.items() if k in cls.__annotations__})


# ---------------------------------------------------------------- 类型基类

class Kind:
    """一种来源。子类只改类属性，不用写方法。"""

    key = ""            # 命令行 / 面板里的名字
    label = ""          # 中文名
    note = ""           # 一句话说明
    always_sync = False  # True = 必定同步（不空转 60 帧）
    iv3 = False          # True = 3 项个体保底 31
    ability_mode = "normal"  # "normal" | "ha"
    supports_ha = False      # 这类能不能开隐藏特性判定

    # ---------- 参数 ----------
    def defaults(self):
        return dict(always_sync=self.always_sync,
                    iv3=self.iv3,
                    ability_mode=self.ability_mode)

    def params(self, opts=None):
        """类型默认值 + 用户覆盖，得到 generate() 的实参。"""
        opts = opts or Options()
        p = self.defaults()
        if opts.iv3 is not None:
            p["iv3"] = opts.iv3
        p.update(
            sync_nature=opts.sync_nature,
            shiny_charm=opts.shiny_charm,
            gender_ratio=opts.gender_ratio,
            fixed_ability=opts.fixed_ability,
            fixed_gender=opts.fixed_gender,
            shiny_locked=opts.shiny_locked,
        )
        if opts.ha and self.supports_ha:
            p["ability_mode"] = "ha"
        return p

    # ---------- 算 ----------
    def generate(self, stream, tsv_, trv_, opts=None):
        return generate(stream, tsv_, trv_, **self.params(opts))

    def at(self, state, frame, tsv_, trv_, opts=None):
        """只看第 frame 帧会出什么。"""
        return search.at(state, frame, self.params(opts), tsv_, trv_)

    def scan(self, state, frames, tsv_, trv_, opts=None, start_frame=0):
        """逐帧扫，返回全部结果（含非闪）。"""
        return search.scan(state, frames, self.params(opts), tsv_, trv_,
                           start_frame=start_frame)

    def shinies(self, state, frames, tsv_, trv_, opts=None, start_frame=0, step=1):
        """每隔 step 帧扫一次，只留闪光点（实时用 step=2，见 search._walk）。"""
        return search.shinies(state, frames, self.params(opts), tsv_, trv_,
                              start_frame=start_frame, step=step)

    def first_shiny(self, state, frames, tsv_, trv_, opts=None, start_frame=0, step=1):
        """最近的闪光点（找不到返回 None）。"""
        return search.first_shiny(state, frames, self.params(opts), tsv_, trv_,
                                  start_frame=start_frame, step=step)

    def __repr__(self):
        return "<Kind %s>" % self.key


# ---------------------------------------------------------------- 具体类型

class Gift(Kind):
    """礼物 / 初始宝可梦：剧情塞给你的那些（御三家、赠送、化石）。

    这类**必定同步**，游戏不空转那 60 帧，也没有保底个体。
    所以它的帧号比 static 更靠前，别拿 static 的帧号来对这只有效。
    """

    key = "gift"
    label = "礼物宝可梦"
    note = "初始御三家 / NPC 赠送 / 化石，必同步、无保底"
    always_sync = True
    iv3 = False


class Static(Kind):
    """定点 / 传说：站在地图上等你对话的那些。

    走完整的同步判定（队伍首位有同步特性时会生效，没有也照样空转 60 帧），
    默认 3 项个体保底 31。
    """

    key = "static"
    label = "定点宝可梦"
    note = "神兽 / 定点 / 徘徊，3 项保底 31"
    always_sync = False
    iv3 = True


class Wild(Kind):
    """野外遇敌。

    ⚠ 只算主 RNG：这一帧会生成什么样的宝可梦。
      「遇到哪只」由第二颗 TinyMT（际遇槽）决定，本模块不涉及。
    """

    key = "wild"
    label = "野生宝可梦"
    note = "草丛 / 洞窟，可带隐藏特性（--ha）"
    always_sync = False
    iv3 = False
    ability_mode = "normal"
    supports_ha = True


# ---------------------------------------------------------------- 注册表

_ALL = [Gift(), Static(), Wild()]
KINDS = {k.key: k for k in _ALL}


def add(kind):
    """注册一个新类型（未来接蛋 / 化石时用）。"""
    if kind.key in KINDS:
        raise ValueError("类型 %r 已存在" % kind.key)
    _ALL.append(kind)
    KINDS[kind.key] = kind
    return kind


def get(key):
    try:
        return KINDS[key]
    except KeyError:
        raise KeyError("没有这个类型：%r（可选：%s）"
                       % (key, ", ".join(names())))


def names():
    return [k.key for k in _ALL]


def table():
    """给文档 / 面板用的类型表：[(key, label, note), ...]"""
    return [(k.key, k.label, k.note) for k in _ALL]
