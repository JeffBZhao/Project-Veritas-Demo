from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    display_id = models.CharField("匿名顯示ID", max_length=50) 
    reputation = models.FloatField("信譽分", default=50.0, db_index=True)
    daily_ap = models.IntegerField("今日剩餘AP", default=10)
    daily_ai_count = models.PositiveIntegerField(default=0)
    last_active_date = models.DateField("上次活躍日期", default=timezone.now)
    last_name_change = models.DateTimeField("上次改名時間", null=True, blank=True)

    def __str__(self):
        return self.display_id
    
    def refresh_ap_if_needed(self):
        today = timezone.now().date()
        if self.last_active_date < today:
            if self.reputation >= 50:
                bonus = int((self.reputation - 50) / 10)
                self.daily_ap = min(10 + bonus, 20)
            else:
                penalty = int((50 - self.reputation) / 10)
                self.daily_ap = max(10 - penalty, 3) 
                
            self.last_active_date = today
            self.save()

class NameHistory(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='name_history')
    old_name = models.CharField("曾用名", max_length=50)
    changed_at = models.DateTimeField("更改時間", auto_now_add=True)
    class Meta:
        ordering = ['-changed_at']

class Tag(models.Model):
    name = models.CharField("標籤名", max_length=50, db_index=True)
    language = models.CharField("語言", max_length=10, default='zh-hant', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        unique_together = ('name', 'language')

    def __str__(self): return f"{self.name} ({self.language})"

class Topic(models.Model):
    title = models.TextField("議題內容")
    author = models.ForeignKey(UserProfile, on_delete=models.CASCADE, verbose_name="發起人")
    source_url = models.URLField("引用鏈接", blank=True, null=True)
    language = models.CharField("語言", max_length=10, default='zh-hant', db_index=True)
    
    EVIDENCE_CHOICES = [
        (0, _('🚫 無外部證據 (純邏輯推演)')),
        (1, _('🥉 Level 1: 單一信源 / 截圖 / 自媒體')),
        (2, _('🥈 Level 2: 主流媒體 / 完整視頻 / 官方通報')),
        (3, _('🥇 Level 3: 交叉驗證 / 學術論文 / 一手數據'))
    ]
    evidence_level = models.IntegerField("證據級別", choices=EVIDENCE_CHOICES, default=0, db_index=True)
    created_at = models.DateTimeField("創建時間", auto_now_add=True, db_index=True)

    STATUS_CHOICES = [
        ('ARGUMENT', _('💡 僅作為論據')),
        ('ACTIVE', _('🔥 活躍議題')),
        ('FROZEN', _('🛑 爭議凍結')),
        ('DISPROVEN', _('❌ 已證偽')),
    ]
    status = models.CharField(choices=STATUS_CHOICES, default='ARGUMENT', max_length=20, db_index=True)

    upvotes = models.IntegerField("支持票", default=0, db_index=True)
    downvotes = models.IntegerField("反對票", default=0)

    motion_fallacy = models.IntegerField("邏輯謬誤", default=0)
    motion_ambiguous = models.IntegerField("定義不清", default=0)
    motion_inflammatory = models.IntegerField("情緒引戰", default=0)
    motion_duplicate = models.IntegerField("重複議題", default=0)
    motion_false_evidence = models.IntegerField("虛假證據評級", default=0)

    embedding_json = models.TextField("向量數據(JSON格式)", blank=True, null=True)
    ai_warning = models.CharField("AI存疑標籤", max_length=255, blank=True, null=True)
    tags = models.ManyToManyField(Tag, related_name='topics', blank=True)

    def __str__(self):
        return self.title[:50] + "..." if len(self.title) > 50 else self.title
    
    def check_freeze_condition(self):
        total_motions = self.motion_fallacy + self.motion_ambiguous + self.motion_inflammatory + self.motion_duplicate + self.motion_false_evidence
        if total_motions >= 5:
            self.status = 'FROZEN'
            self.save()

class Relation(models.Model):
    source = models.ForeignKey(Topic, related_name='outgoing_links', on_delete=models.CASCADE, verbose_name="原議題")
    target = models.ForeignKey(Topic, related_name='incoming_links', on_delete=models.CASCADE, verbose_name="被引用的論據")
    
    TYPE_CHOICES = [
        ('SUPPORT', _('✅ 作為支持論據')),
        ('OPPOSE', _('❌ 作為反駁觀點')),
        ('EXTENSION', _('🔗 延伸為子議題'))
    ]
    relation_type = models.CharField(choices=TYPE_CHOICES, max_length=20, default='SUPPORT', db_index=True)

class VoteRecord(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: unique_together = ('user', 'topic')

class MotionRecord(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE)
    motion_type = models.CharField(max_length=20)
    
    # ✅ 新增：原告提請動議的簡述理由 (讓陪審員能快速定位問題)
    reason = models.CharField("舉報理由", max_length=500, blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: unique_together = ('user', 'topic', 'motion_type')

class JuryTrial(models.Model):
    topic = models.OneToOneField(Topic, on_delete=models.CASCADE, verbose_name="受審議題")
    
    TRIAL_STATUS = [
        ('RECRUITING', _('👨‍⚖️ 徵召陪審員中')), 
        ('DELIBERATING', _('⚖️ 審議中')), 
        ('CONCLUDED', _('🏁 已結案'))
    ]
    status = models.CharField(choices=TRIAL_STATUS, default='RECRUITING', max_length=20, db_index=True)
    
    # ✅ 新增：被告的申訴與反駁理由 (形成對抗制法庭)
    defendant_statement = models.TextField("被告申訴/反駁理由", blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    VERDICT_CHOICES = [
        ('PENDING', _('等待結果')), 
        ('GUILTY', _('有罪 (維持凍結/刪除)')), 
        ('INNOCENT', _('無罪 (解凍/恢復)'))
    ]
    verdict = models.CharField(choices=VERDICT_CHOICES, default='PENDING', max_length=20)
    required_jurors = models.IntegerField(default=7)

class JuryVote(models.Model):
    trial = models.ForeignKey(JuryTrial, on_delete=models.CASCADE, related_name='votes')
    juror = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    
    VOTE_CHOICES = [
        ('GUILTY', _('有罪 (違規)')), 
        ('INNOCENT', _('無罪 (合規)'))
    ]
    vote = models.CharField(choices=VOTE_CHOICES, max_length=20)
    
    # ✅ 新增：陪審員判決意見 (形成過往判例的精華)
    comment = models.CharField("法官意見", max_length=500, blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta: unique_together = ('trial', 'juror')

class Notification(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    message = models.TextField()
    
    # ✅ 新增：區分社交與系統通知
    CATEGORY_CHOICES = [
        ('SOCIAL', _('💬 社交互動')),
        ('SYSTEM', _('⚖️ 系統/司法'))
    ]
    category = models.CharField("通知分類", max_length=20, choices=CATEGORY_CHOICES, default='SYSTEM', db_index=True)
    
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

class ReputationLog(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='rep_logs')
    amount = models.FloatField("變更分數")
    reason = models.CharField("原因", max_length=200)
    topic_id = models.IntegerField("相關議題ID", null=True, blank=True) 
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

class WormholeLink(models.Model):
    topic_a = models.ForeignKey(Topic, related_name='wormholes_from', on_delete=models.CASCADE)
    topic_b = models.ForeignKey(Topic, related_name='wormholes_to', on_delete=models.CASCADE)
    similarity_score = models.FloatField("相似度", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('topic_a', 'topic_b')

    def __str__(self):
        return f"[{self.topic_a.language}] {self.topic_a.id} <-> [{self.topic_b.language}] {self.topic_b.id} ({self.similarity_score})"

# ✅ 新增：公眾對判例的覆核投票 (用於計算熱度與公信力)
class TrialReview(models.Model):
    trial = models.ForeignKey(JuryTrial, on_delete=models.CASCADE, related_name='public_reviews')
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    is_fair = models.BooleanField("認同判決", default=True) # True=認同(讚), False=質疑(踩)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('trial', 'user') # 每人對每個判例只能表態一次