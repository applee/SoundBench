"""Literal Mandarin reading hints. Text for the model is separate from dialogue and subtitles."""

import re

from .records import text

# These are selectable homophone hints, not an automatic pronunciation classifier
# or a phoneme API. Keep each alias a single character to preserve the script rhythm.
POLYPHONES = {
    "重": {"zhong4": "众", "chong2": "虫"},
    "行": {"xing2": "型", "hang2": "航"},
    "长": {"chang2": "常", "zhang3": "掌"},
    "将": {"jiang1": "江", "jiang4": "匠"},
    "降": {"jiang4": "匠", "xiang2": "祥"},
    "还": {"hai2": "孩", "huan2": "环"},
    "中": {"zhong1": "忠", "zhong4": "众"},
    "传": {"chuan2": "船", "zhuan4": "撰"},
    "调": {"tiao2": "条", "diao4": "吊"},
    "为": {"wei2": "围", "wei4": "位"},
    "强": {"qiang2": "墙", "qiang3": "抢", "jiang4": "匠"},
    "单": {"dan1": "丹", "shan4": "善", "chan2": "蝉"},
    "朝": {"chao2": "潮", "zhao1": "招"},
    "和": {"he2": "河", "he4": "贺", "huo2": "活", "huo4": "货", "hu2": "湖"},
    "便": {"bian4": "变", "pian2": "骈"},
    "解": {"jie3": "姐", "jie4": "借", "xie4": "谢"},
    "参": {"can1": "餐", "shen1": "深"},
    "相": {"xiang1": "香", "xiang4": "象"},
    "差": {"cha1": "插", "cha4": "岔", "chai1": "拆", "ci1": "疵"},
    "据": {"ju4": "巨", "ju1": "居"},
    "折": {"zhe2": "哲", "she2": "舌", "zhe1": "遮"},
    "倒": {"dao3": "岛", "dao4": "到"},
    "处": {"chu3": "楚", "chu4": "触"},
    "正": {"zheng1": "征", "zheng4": "政"},
    "禁": {"jin1": "金", "jin4": "进"},
    "称": {"cheng1": "撑", "chen4": "趁", "cheng4": "秤"},
    "冲": {"chong1": "充", "chong4": "铳"},
    "都": {"du1": "督", "dou1": "兜"},
    "率": {"shuai4": "帅", "lv4": "绿"},
    "血": {"xue4": "谑", "xie3": "写"},
    "华": {"hua2": "滑", "hua4": "画"},
    "任": {"ren2": "人", "ren4": "认"},
    "仇": {"chou2": "愁", "qiu2": "求"},
    "区": {"qu1": "驱", "ou1": "欧"},
    "尉": {"wei4": "卫", "yu4": "玉"},
    "乐": {"le4": "仂", "yue4": "月"},
    "曾": {"zeng1": "增", "ceng2": "层"},
    "数": {"shu3": "鼠", "shu4": "树", "shuo4": "硕"},
    "应": {"ying1": "英", "ying4": "硬"},
    "塞": {"sai4": "赛", "sai1": "腮", "se4": "色"},
    "好": {"hao3": "郝", "hao4": "浩"},
    "假": {"jia3": "甲", "jia4": "架"},
}


def compile_rules(prompt, raw):
    """Resolve explicit choices against original occurrences, before dictionary substitutions."""
    body = text(raw, 1600, False)
    hints = [s.strip() for s in re.split(r"[;；\n]", body) if s.strip()]
    if len(hints) > 64 or (body and not hints):
        raise ValueError("本句读音请填写 1–64 条规则")
    normalized = []
    positions = {}
    occupied = set()
    for hint in hints:
        match = re.fullmatch(
            r"([\u3400-\u9fffA-Za-z0-9]{1,20})(?:#([1-9][0-9]{0,3}))?\s*=\s*(\S+)", hint
        )
        if not match:
            raise ValueError("请按 行#2=hang2 或 原词=同音字 填写本句读音")
        word, occurrence, value = match.groups()
        if re.fullmatch(r"[\u3400-\u9fff]{1,32}", value):
            alias = value
        else:
            value = value.lower()
            alias = POLYPHONES.get(word, {}).get(value)
            if not alias:
                raise ValueError("未收录此拼音 · " + word + "。请选择带声调编号的读法或填写中文同音字")
        found = [m.start() for m in re.finditer(re.escape(word), prompt)]
        if occurrence:
            n = int(occurrence)
            found = found[n - 1 : n]
        selector = word + ("#" + occurrence if occurrence else "")
        if not found:
            raise ValueError("原文找不到指定位置 · " + selector)
        for pos in found:
            window = range(pos, pos + len(word))
            if not occupied.isdisjoint(window):
                raise ValueError("本句读音设置重叠 · " + selector)
            occupied.update(window)
            positions[pos] = (word, alias)
        normalized.append(selector + "=" + value)
    return ";".join(normalized), positions


def atoms(line, offset, readings, hints):
    """Keep a matched word atomic at segment boundaries. Never re-read an alias."""
    words = sorted(readings, key=len, reverse=True)
    index = 0
    while index < len(line):
        pos = index + offset
        if pos in hints:
            raw, spoken = hints[pos]
        else:
            raw = next(
                (
                    s
                    for s in words
                    if line.startswith(s, index)
                    and not any(i in hints for i in range(pos + 1, pos + len(s)))
                ),
                line[index],
            )
            spoken = "" if raw == "\n" else readings.get(raw, raw)
        yield raw, spoken
        index += len(raw)
