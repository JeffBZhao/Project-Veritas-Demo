import re
from django import template
from django.utils.translation import gettext as _

register = template.Library()

@register.filter
def trans_notif(message):
    """
    攔截數據庫中的中文通知，提取出動態的標題變量，
    並與 django.po 字典進行匹配翻譯。
    """
    patterns = [
        (r"^⚖️ 【连坐扣分】您曾支持的議題「(.*?)」被法庭裁定違規。信譽分 -1\.0。$", _("⚖️ 【连坐扣分】您曾支持的議題「%(title_snippet)s」被法庭裁定違規。信譽分 -1.0。")),
        (r"^🎖️ 【舉報成功】您舉報的議題「(.*?)」被裁定違規。信譽分 \+1\.0。$", _("🎖️ 【舉報成功】您舉報的議題「%(title_snippet)s」被裁定違規。信譽分 +1.0。")),
        (r"^❌ 【申訴駁回】您的議題「(.*?)」被維持凍結，請謹慎發言。$", _("❌ 【申訴駁回】您的議題「%(title_snippet)s」被維持凍結，請謹慎發言。")),
        (r"^🎉 【沉冤昭雪】您的議題「(.*?)」已獲平反！信譽分恢復 \+10\.0，退還 5 AP。$", _("🎉 【沉冤昭雪】您的議題「%(title_snippet)s」已獲平反！信譽分恢復 +10.0，退還 5 AP。")),
        (r"^⚠️ 【惡意舉報】您舉報的議題「(.*?)」被法庭裁定合規。信譽分 -5\.0。$", _("⚠️ 【惡意舉報】您舉報的議題「%(title_snippet)s」被法庭裁定合規。信譽分 -5.0。")),
        (r"^🛡️ 【虛驚一場】您支持的議題「(.*?)」已勝訴並解凍。$", _("🛡️ 【虛驚一場】您支持的議題「%(title_snippet)s」已勝訴並解凍。")),
        (r"^🛑 【強制熔斷】您的議題「(.*?)」收到大量爭議舉報，已被系統強制凍結且扣除 10 信譽分。如遇惡意舉報，請前往議題頁面提交申訴！$", _("🛑 【強制熔斷】您的議題「%(title_snippet)s」收到大量爭議舉報，已被系統強制凍結且扣除 10 信譽分。如遇惡意舉報，請前往議題頁面提交申訴！")),
        (r"^🛑 【強制熔斷】您的議題「(.*?)」已被強制凍結且扣除 10 信譽分。$", _("🛑 【強制熔斷】您的議題「%(title_snippet)s」已被強制凍結且扣除 10 信譽分。"))
    ]
    
    for pattern, trans_string in patterns:
        match = re.match(pattern, message)
        if match:
            # ✅ 新增社交邏輯：如果正則匹配出 3 個組 (回覆)，或 2 個組 (點讚)，分別映射變量
            if len(match.groups()) == 3:
                user = match.group(1)
                title_snippet = match.group(2)
                stance_raw = match.group(3)
                stance_en = "extension" if stance_raw == "延伸" else "opposition" if stance_raw == "反對" else "supporting view"
                return trans_string % {'user': user, 'title_snippet': title_snippet, 'stance': stance_en}
            elif len(match.groups()) == 2:
                title_snippet = match.group(1)
                user = match.group(2)
                return trans_string % {'title_snippet': title_snippet, 'user': user}
            else:
                title_snippet = match.group(1)
                return trans_string % {'title_snippet': title_snippet}