import json


# 统一 JSON 序列化：保留中文文本，并拒绝 NaN/Infinity 等非标准数值。
def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)
