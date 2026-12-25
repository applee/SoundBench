"""Offline Chinese-to-English sound prompts. No network access or model downloads."""

import re
import threading
from functools import lru_cache

from .config import MODELS
from .model_store import Store

_LOCK = threading.Lock()
_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
# Do not split decimal durations or English abbreviations.
_BREAK = re.compile(r"[，,、；;。！？!?\n]+|并伴(?:随(?:着)?|有)|随后伴有")
_MARKER = re.compile(r"\bX[ -]?(\d{2})[ -]?X\b", re.I)

# The base model translates 破风声 as "windbreaker" and 无混响 as
# "uncomplicated". Protect acoustic terms while translating the surrounding prose.
_TERMS = {
    "金属碰撞": "metallic clash",
    "金属撞击": "metal impact",
    "金属重击": "heavy metal impact",
    "金属摩擦": "metal scraping",
    "金属颤音": "metallic ringing",
    "刀剑碰撞": "swords clashing",
    "挥刀破风": "blade whoosh",
    "刀风": "blade swish",
    "破风": "air whoosh",
    "挥刀": "sword swing",
    "拔刀": "blade being drawn",
    "拔剑": "sword being drawn",
    "重剑": "heavy sword",
    "长刀": "long blade",
    "大刀": "broadsword",
    "青龙偃月刀": "guandao polearm",
    "甲片": "armor plates",
    "刀刃": "blade",
    "重击": "heavy impact",
    "闷响": "muffled thud",
    "撞击": "impact",
    "爆炸": "explosion",
    "火焰爆燃": "burst of fire",
    "爆燃": "sudden ignition",
    "余火": "glowing embers",
    "一声": "a single",
    "一次": "a single",
    "单次": "a single",
    "两声": "two",
    "三声": "three",
    "虫鸣": "insects chirping",
    "龙咆哮": "dragon roar",
    "火雨": "rain of fire",
    "龙吟": "dragon roar",
    "龙吼": "dragon roar",
    "噼里啪啦": "crackling",
    "噼啪": "crackling",
    "噼里啪啦作响": "crackling",
    "吱呀": "creaking",
    "嘎吱": "creaking",
    "沙沙作响": "rustling",
    "沙沙": "rustling",
    "呼啸": "whistling rush",
    "鸟鸣": "birdsong",
    "水花": "splashing water",
    "脚步": "footsteps",
    "马蹄": "hoofbeats",
    "雷鸣": "thunder",
    "惊雷": "thunderclap",
    "战鼓": "war drums",
    "战场": "battlefield",
    "树林": "forest",
    "风声": "wind",
    "刀剑交击": "swords clashing",
    "铁甲": "iron armor",
    "盔甲": "armor",
    "铠甲": "armor",
    "盔甲摩擦": "armor scraping",
    "铠甲碰撞": "armor clanking",
    "铁甲碰撞": "iron armor clanking",
    "盔甲碰撞": "armor clanking",
    "碰撞": "collision",
    "格挡": "weapon block",
    "击中": "striking",
    "铁盾": "iron shield",
    "盾牌": "shield",
    "挥过耳边": "swinging past the ear",
    "挥过": "swinging past",
    "挥动": "swinging",
    "划破空气": "cutting through the air",
    "快速": "fast",
    "迅速": "swiftly",
    "强烈": "intense",
    "有力": "powerful",
    "轻微": "subtle",
    "短暂": "brief",
    "金属": "metal",
    "玻璃破碎": "glass shattering",
    "爆裂": "cracking",
    "雷声": "thunder",
    "倾盆大雨": "heavy rain",
    "木头的噼啪声": "crackling wood",
    "落叶沙沙作响": "rustling fallen leaves",
    "树叶沙沙作响": "rustling leaves",
    "钢刀": "steel blade",
    "长剑": "longsword",
    "快速挥过": "swinging past quickly",
    "挥过空气": "swinging through the air",
    "划过空气": "slicing through the air",
    "快速挥动": "swinging quickly",
    "锋利": "sharp",
    "尖锐": "sharp",
    "低频冲击": "deep bass impact",
    "尾音": "decaying tail",
    "余响": "resonant decay",
    "回响": "echo",
    "混响": "reverb",
    "短促有力": "short and punchy",
    "重击铠甲": "heavy blow against armor",
    "火焰噼啪": "fire crackling",
    "火星四溅": "sparks flying",
    "火花四溅": "sparks flying",
    "火球落地爆炸": "fireball exploding on impact",
    "落地爆炸": "explosion on impact",
    "弓弦": "bowstring",
    "箭矢": "arrows",
    "箭雨": "volley of arrows",
    "马蹄疾驰": "galloping hoofbeats",
    "奔跑": "running",
    "泥地": "muddy ground",
    "金属落地": "metal dropping to the ground",
    "按键": "key press",
    "按钮点击": "button click",
    "点击": "click",
    "提示音": "notification chime",
    "升级": "level up",
    "金币掉落": "coins dropping",
    "金币拾取": "coin pickup",
    "雨声": "rainfall",
    "雨滴": "raindrops",
    "水滴": "water drops",
    "海浪": "ocean waves",
    "流水": "flowing water",
    "溪流": "stream",
    "篝火": "campfire",
    "树叶": "leaves",
    "从远到近": "approaching from a distance",
    "从近到远": "receding into the distance",
    "从右向左": "from right to left",
    "从左向右": "from left to right",
    "环境音": "ambient sound",
    "音效": "sound effect",
    "拟音": "foley",
    "干声": "dry recording",
    "干音": "dry recording",
    "干净": "clean",
    "清晰": "clear",
    "近距离": "close up",
    "近场": "close mic",
    "贴耳": "very close to the ear",
    "远处": "distant",
    "低频": "low frequencies",
    "低沉": "deep",
    "厚重": "full-bodied",
    "沉重": "heavy",
    "清脆": "crisp",
    "短促": "short",
    "短促干脆": "short and sharp",
    "立体声": "stereo",
    "单声道": "mono",
    "可循环": "seamless loop",
    "循环播放": "seamless loop",
    "由远及近": "approaching from a distance",
    "由近及远": "receding into the distance",
    "从左到右": "from left to right",
    "从右到左": "from right to left",
    "由左到右": "from left to right",
    "由右到左": "from right to left",
}
# Keep uncommon instrument names intact when the optional general translator is used.
_INSTRUMENTS = {
    "古琴": "guqin",
    "古筝": "guzheng",
    "竹笛": "bamboo flute",
    "曲笛": "qudi bamboo flute",
    "洞箫": "xiao bamboo flute",
    "琵琶": "pipa",
    "二胡": "erhu",
    "扬琴": "yangqin",
    "唢呐": "suona",
    "编钟": "Chinese bronze chimes",
    "大提琴": "cello",
    "小提琴": "violin",
    "中提琴": "viola",
    "低音提琴": "double bass",
    "圆号": "French horn",
    "长笛": "flute",
    "钢琴": "piano",
    "木管": "woodwinds",
    "铜管": "brass",
    "弦乐": "strings",
    "低弦": "low strings",
    "定音鼓": "timpani",
    "手鼓": "hand drum",
    "合成器": "synthesizer",
    "电吉他": "electric guitar",
    "木吉他": "acoustic guitar",
}
_TERMS.update(_INSTRUMENTS)
_TERMS.update(
    {
        "背景音乐": "background music",
        "国风背景音乐": "traditional Chinese game score",
        "中国风": "traditional Chinese style",
        "国风": "traditional Chinese style",
        "纯器乐": "instrumental only",
        "纯音乐": "instrumental music",
        "器乐主题曲": "instrumental theme",
        "主题曲": "theme music",
        "主旋律": "main melody",
        "管弦乐": "orchestral music",
        "前奏": "intro",
        "尾奏": "outro",
        "适合循环播放": "loopable",
        "循环配乐": "loopable game score",
        "探索配乐": "exploration music",
        "战斗配乐": "combat music",
        "游戏配乐": "game score",
        "紧张": "tense",
        "舒缓": "relaxed",
        "空灵": "ethereal",
        "稀疏": "sparse",
        "弦乐拨奏": "pizzicato strings",
        "拨弦": "plucked strings",
        "五声音阶": "pentatonic scale",
    }
)
_EXCLUSIONS = {
    "歌词": "lyrics",
    "歌声": "singing",
    "音乐": "music",
    "背景音乐": "background music",
    "配乐": "music",
    "BGM": "music",
    "人声": "human voices",
    "说话声": "speech",
    "旁白": "narration",
    "混响": "reverb",
    "回声": "echo",
    "背景音": "background noise",
    "环境音": "ambience",
    "噪音": "noise",
    "噪声": "noise",
    "底噪": "background noise",
    "杂音": "noise",
    "撞击声": "impact sound",
    "碰撞声": "collision sound",
    "音乐和人声": "music or human voices",
    "背景音乐和人声": "background music or human voices",
    "人声和音乐": "human voices or music",
    "人声和背景音乐": "human voices or background music",
}
_NEGATIONS = ("没有", "无", "不要", "不带", "不含", "不需要")
_TERMS.update({prefix + term: "no " + en for term, en in _EXCLUSIONS.items() for prefix in _NEGATIONS})


def _matcher(terms):
    ordered = sorted(terms, key=len, reverse=True)
    return re.compile("(" + "|".join(map(re.escape, ordered)) + ")(?:的声音|声音|声)?")


_KEY = _matcher(_TERMS)
_GLUE = re.compile(
    r"的|一把|一阵|一面|带有|带出|传来|发出|伴随着|伴随|伴着|夹杂|和|与|然后|接着|紧接着|紧接|后|响起|在|上|了|"
    r"砍在|砍中|劈中|砸中|劈在|砸在|\s+"
)
# Let the general model handle adjectives when context is available.
_PROTECTED = {
    *_INSTRUMENTS,
    "战鼓",
    "青龙偃月刀",
    "龙吟",
    "破风",
    "挥刀破风",
    "刀风",
    "闷响",
    "沙沙作响",
    "吱呀",
    "噼啪",
    "甲片",
    "金属碰撞",
    "龙吼",
    "拟音",
    "干声",
    "火雨",
    "尾音",
    "火星四溅",
}
_PROSE = _matcher(term for term in _TERMS if term.startswith(_NEGATIONS) or term in _PROTECTED)
_OFFLINE_ERROR = "本地翻译资源不可用，请检查 models/translation 或直接填写英文提示词。"
_TRANSLATION_ERROR = "这段描述未能可靠地转成英文，请拆成更短的句子或直接填写英文。"


@lru_cache(maxsize=1)
def _load(folder):
    try:
        import ctranslate2
        import sentencepiece

        engine = ctranslate2.Translator(
            str(folder), device="cpu", compute_type="int8", inter_threads=1, intra_threads=3
        )
        source, target = (
            sentencepiece.SentencePieceProcessor(model_file=str(folder / name))
            for name in ("source.spm", "target.spm")
        )
        return engine, source, target
    except (OSError, ImportError, RuntimeError, ValueError) as exc:
        raise ValueError(_OFFLINE_ERROR) from exc


def _infer(parts, folder=None):
    if folder is None:
        raise ValueError(_OFFLINE_ERROR)
    engine, source, target = _load(folder)
    tokens = [source.encode(part, out_type=str) + ["</s>"] for part in parts]
    if any(len(t) > 480 for t in tokens):
        raise ValueError(_TRANSLATION_ERROR)
    results = engine.translate_batch(
        tokens,
        beam_size=3,
        max_decoding_length=512,
        max_input_length=512,
        max_batch_size=8,
        no_repeat_ngram_size=5,
    )
    output = []
    for result in results:
        hyp = result.hypotheses[0]
        en = target.decode(hyp).replace("♪", "").strip(" .-–，,\n")
        if not en or "<unk>" in en or _HAN.search(en) or len(hyp) >= 512:
            raise ValueError(_TRANSLATION_ERROR)
        output.append(en)
    return output


def _prepare(part):
    # English-only fragments and full glossary matches need no neural translation.
    if not _HAN.search(part):
        return part, None
    # Common production tags are better as short English phrases than dialogue.
    tags, rest = [], part
    while rest:
        term = _KEY.match(rest)
        glue = _GLUE.match(rest)
        if term:
            tags.append(_TERMS[term[1]])
            rest = rest[term.end() :]
        elif glue:
            bridge = glue[0]
            if bridge[0] in "砍劈砸":
                tags.append("striking")
            elif tags and bridge in ("和", "与", "伴随", "伴随着"):
                tags.append("and")
            rest = rest[glue.end() :]
        else:
            break
    if tags and not rest:
        return " ".join(tags), None
    if _MARKER.search(part):
        return part, []
    names = []

    def protect(match):
        index = len(names)
        names.append(_TERMS[match[1]])
        return f" X{index:02d}X "

    protected = _PROSE.sub(protect, part).strip()
    if len(names) > 24:
        raise ValueError(_TRANSLATION_ERROR)
    if names and not _HAN.search(protected):
        return _MARKER.sub(lambda m: names[int(m[1])], protected), None
    return protected, names


def _restore(translated, original, names, folder=None):
    if not names:
        return translated
    # Models occasionally drop or reorder placeholders. Do not silently lose a
    # qualifier (e.g. "no music") or allow internal markers into the prompt.
    ids = [int(i) for i in _MARKER.findall(translated)]
    if sorted(ids) == list(range(len(names))):
        return _MARKER.sub(lambda m: names[int(m[1])], translated)
    # Retry the full natural phrase without placeholders. For excluded sounds,
    # declining the translation is safer than flipping the meaning.
    if any(term.startswith("no ") for term in names):
        raise ValueError(_TRANSLATION_ERROR)
    return _infer([original], folder)[0]


@lru_cache(maxsize=128)
def _translate_zh(text, folder):
    parts = [p.strip() for p in _BREAK.split(text) if p.strip()]
    if len(parts) > 64:
        raise ValueError(_TRANSLATION_ERROR)
    prepared = [_prepare(p) for p in parts]
    need_mt = [phrase for phrase, terms in prepared if terms is not None]
    translated = iter(_infer(need_mt, folder) if need_mt else ())
    output = [
        phrase if terms is None else _restore(next(translated), p, terms, folder)
        for p, (phrase, terms) in zip(parts, prepared, strict=True)
    ]
    en = " ".join(", ".join(output).split())
    if not re.search("[a-zA-Z]", en) or len(en) > 1024:
        raise ValueError(_TRANSLATION_ERROR)
    return en


def translate(text: str) -> str:
    """Produce an editable offline caption. English is returned verbatim."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("请先填写声音描述。")
    if len(text) > 1024:
        raise ValueError("请将声音描述缩短到 1024 个字符以内。")
    if not _HAN.search(text):
        return text
    with _LOCK:
        try:
            try:
                folder = Store(MODELS).path("translation")
            except (OSError, ValueError, KeyError):
                folder = None
            return _translate_zh(text, folder)
        except (RuntimeError, OSError) as exc:
            raise ValueError(_TRANSLATION_ERROR) from exc
