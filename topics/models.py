from django.db import models
from django.db.models import Count
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
import secrets
import json
import uuid
import hashlib
from datetime import timedelta


class SitePhaseConfig(models.Model):
    PHASE_CHOICES = [
        ('PIONEER', _('拓荒者階段')),
        ('NORMAL', _('一般階段')),
    ]

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    phase = models.CharField(max_length=10, choices=PHASE_CHOICES, default='NORMAL')
    milestone_topics = models.PositiveIntegerField(default=500)
    milestone_users = models.PositiveIntegerField(default=100)

    class Meta:
        verbose_name = _('網站階段設定')
        verbose_name_plural = _('網站階段設定')

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def current(cls):
        return cls.objects.first() or cls(phase='NORMAL')


class UserProfile(models.Model):
    VERIFICATION_STATUS_CHOICES = [
        ('UNVERIFIED', _('Ghost / Unverified')),
        ('DEMO_VERIFIED', _('Demo Verified')),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    display_id = models.CharField("匿名顯示ID", max_length=50) 
    is_pioneer = models.BooleanField(_("拓荒者"), default=False)
    reputation = models.FloatField("信譽分", default=50.0, db_index=True)
    daily_ap = models.IntegerField("今日剩餘AP", default=10)
    daily_ai_count = models.PositiveIntegerField(default=0)
    verification_status = models.CharField(
        "驗證狀態",
        max_length=20,
        choices=VERIFICATION_STATUS_CHOICES,
        default='UNVERIFIED',
        db_index=True,
    )
    agreed_demo_terms = models.BooleanField("已同意 Demo 認證聲明", default=False)
    verification_accepted_at = models.DateTimeField("Demo 認證時間", null=True, blank=True)
    last_active_date = models.DateField("上次活躍日期", default=timezone.now)
    last_name_change = models.DateTimeField("上次改名時間", null=True, blank=True)

    def __str__(self):
        return self.display_id

    @property
    def is_demo_verified(self):
        return self.verification_status == 'DEMO_VERIFIED'
    
    def refresh_ap_if_needed(self):
        today = timezone.now().date()
        if self.last_active_date < today:
            if self.verification_status == 'UNVERIFIED':
                base_ap = 5
            elif self.reputation >= 50:
                bonus = int((self.reputation - 50) / 10)
                base_ap = min(10 + bonus, 20)
            else:
                penalty = int((50 - self.reputation) / 10)
                base_ap = max(10 - penalty, 3)

            self.daily_ap = base_ap * (3 if SitePhaseConfig.current().phase == 'PIONEER' else 1)

            self.daily_ai_count = 0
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
    created_at = models.DateTimeField(default=timezone.now, editable=False, db_index=True)
    created_by = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_relations',
    )
    STATUS_CHOICES = [
        ('ACTIVE', _('有效連線')),
        ('FROZEN', _('審查凍結')),
        ('SEVERED', _('已切斷')),
    ]
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='ACTIVE', db_index=True)
    off_topic_motions = models.PositiveIntegerField(default=0)

class VoteRecord(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'topic'],
                name='unique_user_topic_vote',
            )
        ]


class UserPostRegionLog(models.Model):
    user = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE,
        related_name='post_region_logs',
    )
    country_code = models.CharField(max_length=2, default='UNKNOWN')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class TopicDailySnapshot(models.Model):
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name='daily_snapshots',
    )
    date = models.DateField(db_index=True)
    support_votes = models.PositiveIntegerField(default=0)
    oppose_votes = models.PositiveIntegerField(default=0)
    net_support = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['topic', 'date'],
                name='unique_topic_daily_snapshot',
            )
        ]

class MotionRecord(models.Model):
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE)
    target_relation = models.ForeignKey(
        Relation,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='motion_records',
    )
    motion_type = models.CharField(max_length=20)
    
    # ✅ 新增：原告提請動議的簡述理由 (讓陪審員能快速定位問題)
    reason = models.CharField("舉報理由", max_length=500, blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'topic', 'motion_type'),
                condition=models.Q(target_relation__isnull=True),
                name='unique_topic_motion_per_user',
            ),
            models.UniqueConstraint(
                fields=('user', 'target_relation', 'motion_type'),
                condition=models.Q(target_relation__isnull=False),
                name='unique_relation_motion_per_user',
            ),
        ]

class JuryTrial(models.Model):
    topic = models.OneToOneField(Topic, on_delete=models.CASCADE, null=True, blank=True, verbose_name="受審議題")
    target_relation = models.ForeignKey(
        Relation,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='jury_trials',
    )
    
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

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('target_relation',),
                condition=models.Q(
                    target_relation__isnull=False,
                    status__in=('RECRUITING', 'DELIBERATING'),
                ),
                name='unique_open_relation_jury_trial',
            ),
        ]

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


class ArticleAnalysis(models.Model):
    """長文邏輯解剖記錄：將文章拆解為前提 / 中間結論 / 最終結論的 DAG。"""
    STATUS_CHOICES = [
        ('PENDING', _('待處理')),
        ('PROCESSING', _('處理中')),
        ('COMPLETED', _('已完成')),
        ('FAILED', _('失敗')),
    ]
    CONCLUSION_CHOICES = [
        ('TRUE', _('真')),
        ('FALSE', _('假')),
        ('UNKNOWN', _('未知')),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='article_analyses', verbose_name=_('提交者'))
    topic = models.ForeignKey('Topic', on_delete=models.SET_NULL, null=True, blank=True, related_name='article_analyses', verbose_name=_('關聯議題'))
    original_title = models.CharField(_('原文標題'), max_length=500)
    original_text = models.TextField(_('原文內容'))
    source_url = models.URLField(_('來源連結'), blank=True)
    dag_json = models.JSONField(_('DAG 圖結構'), blank=True, null=True)
    root_summary = models.TextField(_('結論摘要'), blank=True)
    model_used = models.CharField(_('生成模型'), max_length=120, blank=True, default='')
    conclusion_status = models.CharField(_('根結論狀態'), max_length=20, choices=CONCLUSION_CHOICES, default='UNKNOWN', db_index=True)
    status = models.CharField(_('處理狀態'), max_length=20, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    language = models.CharField(_('輸出語言'), max_length=20, default='zh-hant', db_index=True)
    is_public = models.BooleanField(_('公開報告'), default=False, db_index=True)
    view_count = models.PositiveIntegerField(_('瀏覽次數'), default=0, db_index=True)
    created_at = models.DateTimeField(_('建立時間'), auto_now_add=True, db_index=True)

    @property
    def is_analysis_failed(self):
        if self.status == 'FAILED':
            return True
        if self.status != 'COMPLETED':
            return False
        if not isinstance(self.dag_json, dict):
            return True
        if self.dag_json.get('status') in {'failed', 'skipped'} or self.dag_json.get('error'):
            return True
        nodes = self.dag_json.get('nodes')
        return not isinstance(nodes, list) or not nodes

    @property
    def is_analysis_successful(self):
        return self.status == 'COMPLETED' and not self.is_analysis_failed

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        title = self.original_title[:50]
        return f"{title} ({self.status})" if self.original_title else f"Analysis ({self.status})"


class ArgumentNode(models.Model):
    """DAG 節點：前提、結論、證據、反駁等。"""
    NODE_TYPE_CHOICES = [
        ('PREMISE', _('前提')),
        ('CONCLUSION', _('結論')),
        ('EVIDENCE', _('證據')),
        ('COUNTERARGUMENT', _('反駁')),
        ('ASSUMPTION', _('假設')),
    ]
    RELATION_CHOICES = [
        ('AND', 'AND'),
        ('OR', 'OR'),
        ('NONE', 'NONE'),
    ]
    STATUS_CHOICES = [
        ('TRUE', _('真')),
        ('FALSE', _('假')),
        ('UNKNOWN', _('未知')),
    ]

    analysis = models.ForeignKey(ArticleAnalysis, on_delete=models.CASCADE, related_name='nodes', verbose_name=_('分析記錄'))
    node_id = models.CharField(_('節點ID'), max_length=64, db_index=True)
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children', verbose_name=_('父節點'))
    node_text = models.TextField(_('節點文本'))
    node_type = models.CharField(_('節點類型'), max_length=20, choices=NODE_TYPE_CHOICES, default='PREMISE', db_index=True)
    relation_type = models.CharField(_('邏輯門'), max_length=20, choices=RELATION_CHOICES, default='NONE', db_index=True)
    node_status = models.CharField(_('節點狀態'), max_length=20, choices=STATUS_CHOICES, default='UNKNOWN', db_index=True)
    matched_topic = models.ForeignKey('Topic', on_delete=models.SET_NULL, null=True, blank=True, related_name='matched_argument_nodes', verbose_name=_('匹配議題'))
    match_similarity = models.FloatField(_('相似度'), default=0.0)
    confidence = models.FloatField(_('置信度'), default=0.0)
    order = models.IntegerField(_('順序'), default=0)
    meta = models.JSONField(_('額外元資料'), default=dict, blank=True)

    class Meta:
        unique_together = ('analysis', 'node_id')
        ordering = ['analysis', 'order', 'id']

    def __str__(self):
        return f"{self.analysis_id}:{self.node_id}"


# -------------------- New models for juror eligibility, assignment, challenges, and audit --------------------
class JurorEligibility(models.Model):
    user = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='juror_eligibility')
    eligible = models.BooleanField("是否在候選池", default=False, db_index=True)
    reason = models.CharField("不合格原因", max_length=255, blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.display_id}: {'ELIGIBLE' if self.eligible else 'INELIGIBLE'}"


class CaseAssignment(models.Model):
    assignment_id = models.CharField(max_length=64, unique=True, db_index=True)
    trial = models.ForeignKey(JuryTrial, on_delete=models.CASCADE, related_name='assignments')
    # store anonymized juror identifiers as JSON list (do NOT expose real ids in frontend)
    selected_ids_json = models.TextField(blank=True, null=True)
    eligible_pool_size = models.IntegerField(default=0)
    hash_seed = models.CharField(max_length=128, blank=True, null=True)
    chosen_by = models.CharField(max_length=100, default='system')
    created_at = models.DateTimeField(auto_now_add=True)

    def selected_ids(self):
        try:
            return json.loads(self.selected_ids_json or '[]')
        except Exception:
            return []

    def __str__(self):
        return f"Assignment {self.assignment_id} for trial {self.trial_id}"


class CaseChallenge(models.Model):
    trial = models.ForeignKey(JuryTrial, on_delete=models.CASCADE, related_name='challenges')
    challenger = models.ForeignKey(UserProfile, on_delete=models.CASCADE)
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(UserProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    def __str__(self):
        return f"Challenge by {self.challenger.display_id} on trial {self.trial_id}"


class CaseAuditLog(models.Model):
    trial = models.ForeignKey(JuryTrial, on_delete=models.CASCADE, related_name='audit_logs')
    event_type = models.CharField(max_length=50)
    payload = models.TextField()
    event_hash = models.CharField(max_length=128, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Audit {self.event_type} @ {self.created_at}"


class CaseReviewTrigger(models.Model):
    case = models.ForeignKey(JuryTrial, on_delete=models.CASCADE)
    trigger_type = models.CharField(max_length=30)
    threshold_value = models.FloatField()
    triggered_at = models.DateTimeField(auto_now_add=True)
    reviewed = models.BooleanField(default=False)

    def __str__(self):
        return f"ReviewTrigger {self.trigger_type} for case {self.case_id}"


# -------------------- Helper functions: eligibility, conflict, secure blind assignment --------------------
def is_conflict(user_profile: UserProfile, topic: Topic) -> bool:
    """Basic conflict checks: author, motion participant, previous juror on same topic."""
    if topic.author_id == user_profile.id:
        return True
    if MotionRecord.objects.filter(topic=topic, user=user_profile).exists():
        return True
    # if user previously voted in a trial for this topic
    if JuryVote.objects.filter(trial__topic=topic, juror=user_profile).exists():
        return True
    return False


def is_relation_conflict(user_profile: UserProfile, relation: Relation) -> bool:
    if relation.created_by_id == user_profile.id:
        return True
    if relation.source.author_id == user_profile.id or relation.target.author_id == user_profile.id:
        return True
    if MotionRecord.objects.filter(target_relation=relation, user=user_profile).exists():
        return True
    if JuryVote.objects.filter(trial__target_relation=relation, juror=user_profile).exists():
        return True
    return False


def get_jury_threshold() -> float:
    total_users = UserProfile.objects.count()
    if total_users == 0:
        return 60.0

    top_30_index = max(0, int(total_users * 0.3) - 1)
    try:
        dynamic_threshold = UserProfile.objects.order_by('-reputation').values_list(
            'reputation', flat=True
        )[top_30_index]
        return max(50.1, dynamic_threshold)
    except IndexError:
        return 60.0


def get_eligible_jurors(
    topic: Topic,
    min_reputation: float | None = None,
    max_daily_trials: int = 3,
    target_relation: Relation | None = None,
):
    """Return a queryset/list of UserProfile that match basic eligibility rules.

    Rules implemented:
    - DEMO_VERIFIED
    - reputation >= the shared dynamic threshold (or an explicit override)
    - exclude topic author and direct conflict participants
    - no significant negative reputation changes in last 30 days
    - not exceeding today's max trials
    """
    from django.db.models import Q

    if min_reputation is None:
        min_reputation = get_jury_threshold()

    cutoff = timezone.now() - timedelta(days=30)
    candidates = UserProfile.objects.filter(
        verification_status='DEMO_VERIFIED',
        reputation__gte=min_reputation,
    ).exclude(id=topic.author_id)

    eligible = []
    for u in candidates:
        # exclude if conflict
        if target_relation and is_relation_conflict(u, target_relation):
            continue
        if is_conflict(u, topic):
            continue
        # exclude if negative reputation events in last 30 days
        if ReputationLog.objects.filter(user=u, created_at__gte=cutoff, amount__lt=0).exists():
            continue
        # exclude if exceeded today's trial participation
        today_count = JuryVote.objects.filter(juror=u, created_at__date=timezone.now().date()).count()
        if today_count >= max_daily_trials:
            continue
        eligible.append(u)

    return eligible


def select_random_jurors(
    topic: Topic,
    required_jurors: int = None,
    min_reputation: float | None = None,
    target_relation: Relation | None = None,
):
    """Securely select jurors from eligible pool using cryptographic randomness.

    Returns: CaseAssignment instance and list of selected user ids (anonymized mapping should be applied elsewhere).
    """
    trial = (
        target_relation.jury_trials.order_by('-id').first()
        if target_relation
        else getattr(topic, 'jurytrial', None)
    )
    if required_jurors is None:
        required_jurors = trial.required_jurors if trial else 7
    if trial is None:
        raise ValueError('A jury trial must exist before selecting jurors.')

    eligible = get_eligible_jurors(
        topic,
        min_reputation=min_reputation,
        target_relation=target_relation,
    )
    pool_size = len(eligible)
    if pool_size < required_jurors:
        # record audit log and raise
        payload = json.dumps({'reason': 'insufficient_pool', 'pool_size': pool_size, 'required': required_jurors})
        h = hashlib.sha256(payload.encode()).hexdigest()
        CaseAuditLog.objects.create(trial=trial, event_type='assignment_failed', payload=payload, event_hash=h)
        return None, []

    # Anti-collusion helpers
    def co_vote_count(u1_id, u2_id, window_days=180):
        cutoff = timezone.now() - timedelta(days=window_days)
        return JuryVote.objects.filter(juror_id__in=[u1_id, u2_id], created_at__gte=cutoff).values('trial').annotate(c=Count('id')).filter(c__gte=2).count()

    def has_collusion(candidate_id, selected_ids, threshold=3, window_days=180):
        # returns True if candidate shows collusion with any already selected juror
        for sid in selected_ids:
            if co_vote_count(candidate_id, sid, window_days=window_days) >= threshold:
                return True
        return False

    # use secrets for cryptographic randomness but avoid obvious colluders
    rnd = secrets.SystemRandom()
    pool_ids = [u.id for u in eligible]
    attempts = 0
    max_attempts = 20
    selected = None
    while attempts < max_attempts:
        attempts += 1
        cand = rnd.sample(pool_ids, k=required_jurors)
        # check pairwise collusion
        bad = False
        for i in range(len(cand)):
            if has_collusion(cand[i], [x for x in cand if x != cand[i]]):
                bad = True
                break
        if not bad:
            selected = cand
            break

    if selected is None:
        # fallback to naive selection
        selected = rnd.sample(pool_ids, k=required_jurors)

    # create deterministic seed hash for auditability
    seed = str(uuid.uuid4())
    seed_hash = hashlib.sha256((seed + ''.join(map(str, sorted(selected)))).encode()).hexdigest()

    assignment = CaseAssignment.objects.create(
        assignment_id=hashlib.sha1((seed + str(timezone.now().timestamp())).encode()).hexdigest(),
        trial=trial,
        selected_ids_json=json.dumps(selected),
        eligible_pool_size=pool_size,
        hash_seed=seed_hash,
        chosen_by='system',
    )

    # write audit log
    audit_payload = json.dumps({'assignment_id': assignment.assignment_id, 'eligible_pool_size': pool_size, 'seed_hash': seed_hash, 'selected': selected})
    audit_hash = hashlib.sha256(audit_payload.encode()).hexdigest()
    CaseAuditLog.objects.create(trial=trial, event_type='assignment_created', payload=audit_payload, event_hash=audit_hash)

    return assignment, selected