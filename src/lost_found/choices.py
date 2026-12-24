"""Lists offered when posting. Edit here; no migration is needed (feature 1, FR-2.4, BR-2.6)."""

OTHER = "__other__"

CATEGORIES = [
    "ภาชนะใส่น้ำ", "กระเป๋า", "กระเป๋าสตางค์", "โทรศัพท์และอุปกรณ์", "คอมพิวเตอร์และแท็บเล็ต", "หูฟัง",
    "กุญแจ", "บัตรและเอกสาร", "หนังสือและเครื่องเขียน", "เสื้อผ้า", "แว่นตา", "เครื่องประดับและนาฬิกา",
    "ร่ม", "อุปกรณ์กีฬา",
]
COLORS = [
    "ดำ", "ขาว", "เทา", "แดง", "ชมพู", "ส้ม", "เหลือง", "เขียว", "ฟ้า", "น้ำเงิน", "ม่วง", "น้ำตาล",
    "เงิน", "ทอง", "หลายสี",
]
PLACES = [
    "โรงอาหาร", "ห้องสมุด", "อาคารเรียน", "ห้องประชุม", "สนามกีฬา", "ลานจอดรถ", "ห้องน้ำ", "หอพัก",
    "ป้ายรถ/จุดรอรถ", "ห้องประชาสัมพันธ์",
]


def canonical(text, options, prefix=""):
    """Tidy typed text and reuse the listed spelling, so both sides can match (BR-4.5)."""
    text = " ".join(text.split())
    if prefix and text.startswith(prefix):
        text = text[len(prefix):].strip() or text
    same = {option.replace(" ", ""): option for option in options}
    return same.get(text.replace(" ", ""), text)
