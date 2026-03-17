from django.contrib import admin
from .models import UserProfile, Topic, Relation, VoteRecord, MotionRecord, JuryTrial, JuryVote, Notification

# 註冊所有模型，方便我們在 Django Admin 裡直接查看和修改數據
admin.site.register(UserProfile)
admin.site.register(Topic)
admin.site.register(Relation)
admin.site.register(VoteRecord)
admin.site.register(MotionRecord)
admin.site.register(JuryTrial)
admin.site.register(JuryVote)
admin.site.register(Notification)