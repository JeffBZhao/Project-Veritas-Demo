from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseRedirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db.models import Q
from django.db import transaction
from django.core.paginator import Paginator
from django.db.models import Q, Count  # ✅ 確保引入了 Count
import random
import json
import hashlib

from django.utils.translation import gettext as _
from topics.models import (
    Topic,
    Relation,
    SitePhaseConfig,
    VoteRecord,
    MotionRecord,
    JuryTrial,
    JuryVote,
    Notification,
    ReputationLog,
    UserProfile,
    is_conflict,
    is_relation_conflict,
)
from topics.models import select_random_jurors, CaseAssignment, CaseAuditLog, get_jury_threshold
from topics.ai_utils import find_similar_topics
from .users import get_and_refresh_profile, get_base_context


OFF_TOPIC_FREEZE_REASON = '與主題無關連線凍結後待陪審團覆核'
OFF_TOPIC_SUCCESS_REASON = '成功舉報與主題無關的論點連線'
OFF_TOPIC_UNSUCCESSFUL_REASON = '惡意提請與主題無關動議，干擾社區秩序'


def _phase_blocked_response(request):
    phase = SitePhaseConfig.current()
    if phase.phase != 'PIONEER':
        return None
    context = get_base_context(request)
    context.update({
        'phase_config': phase,
        'current_topics': Topic.objects.count(),
        'current_users': UserProfile.objects.count(),
    })
    return render(request, 'topics/phase_notice.html', context)


def _trial_subject_topic(trial):
    if trial.topic_id:
        return trial.topic
    return trial.target_relation.source


def _trial_defendant(trial):
    if trial.topic_id:
        return trial.topic.author
    relation = trial.target_relation
    return relation.created_by or relation.source.author


def _trial_motion_records(trial):
    if trial.target_relation_id:
        return MotionRecord.objects.filter(target_relation=trial.target_relation)
    return MotionRecord.objects.filter(topic=trial.topic)

def settle_trial(trial):
    trial.status = 'CONCLUDED'
    guilty_votes = trial.votes.filter(vote='GUILTY').count()
    innocent_votes = trial.votes.filter(vote='INNOCENT').count()
    topic = trial.topic
    relation = trial.target_relation
    if relation:
        topic = relation.source
        title_snippet = topic.title[:40] + ("..." if len(topic.title) > 40 else "")

        if guilty_votes > innocent_votes:
            trial.verdict = 'GUILTY'
            relation.status = 'SEVERED'
            relation.save(update_fields=['status'])
            for motion in _trial_motion_records(trial).select_related('user'):
                motion.user.reputation += 1.0
                motion.user.save(update_fields=['reputation'])
                Notification.objects.create(
                    user=motion.user,
                    message=_('🎖️ 【舉報成功】您舉報的論點連線「%(title)s」已確認與主題無關。信譽分 +1.0。') % {
                        'title': title_snippet,
                    },
                )
                ReputationLog.objects.create(
                    user=motion.user,
                    amount=1.0,
                    reason=OFF_TOPIC_SUCCESS_REASON,
                    topic_id=relation.target_id,
                )
        else:
            trial.verdict = 'INNOCENT'
            relation.status = 'ACTIVE'
            relation.off_topic_motions = 0
            relation.save(update_fields=['status', 'off_topic_motions'])
            creator = relation.created_by or relation.source.author
            creator.reputation += 3.0
            creator.daily_ap += 5
            creator.save(update_fields=['reputation', 'daily_ap'])
            ReputationLog.objects.filter(
                user=creator,
                topic_id=relation.target_id,
                amount=-3.0,
                reason=OFF_TOPIC_FREEZE_REASON,
            ).delete()
            Notification.objects.create(
                user=creator,
                message=_('🎉 【判決平反】您的論點連線「%(title)s」確認與主題相關，已恢復並退還 5 AP 與 3 信譽分。') % {
                    'title': title_snippet,
                },
            )
            for motion in _trial_motion_records(trial).select_related('user'):
                motion.user.reputation -= 5.0
                motion.user.save(update_fields=['reputation'])
                Notification.objects.create(
                    user=motion.user,
                    message=_('⚠️ 【惡意舉報】您舉報的論點連線「%(title)s」確認與主題相關。信譽分 -5.0。') % {
                        'title': title_snippet,
                    },
                )
                ReputationLog.objects.create(
                    user=motion.user,
                    amount=-5.0,
                    reason=OFF_TOPIC_UNSUCCESSFUL_REASON,
                    topic_id=relation.target_id,
                )
        trial.save()
        return

    title_snippet = topic.title[:40] + ("..." if len(topic.title) > 40 else "")

    if guilty_votes > innocent_votes:
        trial.verdict = 'GUILTY'
        topic.status = 'DISPROVEN' 
        topic.save()

        voters = VoteRecord.objects.filter(topic=topic).exclude(user=topic.author)
        for v in voters:
            v.user.reputation -= 1.0
            v.user.save()
            Notification.objects.create(user=v.user, message=_('⚖️ 【連帶扣分】您曾支持的議題「%(title)s」被法庭裁定違規。信譽分 -1.0。') % {'title': title_snippet})
            ReputationLog.objects.create(user=v.user, amount=-1.0, reason="支持的觀點被法庭判定違規 (連坐)", topic_id=topic.id)

        motioners = MotionRecord.objects.filter(topic=topic)
        for m in motioners:
            m.user.reputation += 1.0
            m.user.save()
            Notification.objects.create(user=m.user, message=_('🎖️ 【舉報成功】您舉報的議題「%(title)s」被裁定違規。信譽分 +1.0。') % {'title': title_snippet})

        Notification.objects.create(user=topic.author, message=_('❌ 【申訴駁回】您的議題「%(title)s」維持凍結，請謹慎發言。') % {'title': title_snippet})
        ReputationLog.objects.create(user=topic.author, amount=0.0, reason="⚖️ 法庭終審裁定違規，申訴駁回 (實際 -10 扣分已在觸發熔斷時執行)", topic_id=topic.id)
    else:
        trial.verdict = 'INNOCENT'
        topic.status = 'ACTIVE' 
        topic.motion_fallacy = 0
        topic.motion_ambiguous = 0
        topic.motion_inflammatory = 0
        topic.motion_duplicate = 0
        topic.motion_false_evidence = 0
        topic.save()

        topic.author.reputation += 10.0 
        topic.author.daily_ap += 5 
        topic.author.save()
        Notification.objects.create(user=topic.author, message=_('🎉 【判決平反】您的議題「%(title)s」已獲平反！信譽分恢復 +10.0，退還 5 AP。') % {'title': title_snippet})
        ReputationLog.objects.filter(user=topic.author, topic_id=topic.id, amount=-10.0).delete()

        motioners = MotionRecord.objects.filter(topic=topic)
        for m in motioners:
            m.user.reputation -= 5.0 
            m.user.save()
            Notification.objects.create(user=m.user, message=_('⚠️ 【惡意舉報】您舉報的議題「%(title)s」被法庭裁定合規。信譽分 -5.0。') % {'title': title_snippet})
            ReputationLog.objects.create(user=m.user, amount=-5.0, reason="惡意提請動議，干擾社區秩序", topic_id=topic.id)

        voters = VoteRecord.objects.filter(topic=topic).exclude(user=topic.author)
        for v in voters:
            Notification.objects.create(user=v.user, message=_('🛡️ 【確認無違規】您支持的議題「%(title)s」已勝訴並解凍。') % {'title': title_snippet})
    trial.save()

@login_required
def submit_motion(request, topic_id, motion_type):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    if request.method != 'POST': return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

    valid_motion_types = {
        'fallacy',
        'ambiguous',
        'inflammatory',
        'duplicate',
        'false_evidence',
    }
    if motion_type not in valid_motion_types:
        messages.error(request, _("無效的程序性動議類型。"))
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    
    topic = get_object_or_404(Topic, pk=topic_id)
    profile = get_and_refresh_profile(request.user)
    reason = request.POST.get('reason', '').strip()[:500]

    if topic.author_id == profile.id:
        messages.error(request, _("您不能對自己發起的議題提交程序性動議。"))
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    
    if profile.verification_status != 'DEMO_VERIFIED':
        messages.error(request, _("🚫 您目前為 Ghost / Unverified 帳戶，無法提起司法動議。請先在個人設定頁完成 Demo 認證。"))
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

    if topic.status in ['FROZEN', 'DISPROVEN']:
        messages.error(request, _("⚠️ 該議題已被凍結或判為違規，無法繼續提起動議。"))
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
        
    try:
        if topic.jurytrial.verdict == 'INNOCENT':
            messages.error(request, _("🛡️ 此議題已在眾議庭中勝訴並獲得「社區豁免權」，無法再次被舉報。"))
            return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    except JuryTrial.DoesNotExist: pass
    
    if profile.reputation < 40:
        messages.error(request, _("🚫 您的信譽分低於 40，已被限制使用「程序性動議」功能。"))
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
        
    if MotionRecord.objects.filter(user=profile, topic=topic, motion_type=motion_type).exists():
        messages.warning(request, _("您已經提交過該動議，請勿重複提交。"))
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    
    cost = 2
    if profile.daily_ap < cost:
        messages.error(request, _("精力值不足！提起動議需要 %(cost)s AP。") % {'cost': cost})
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

    if motion_type == 'fallacy': topic.motion_fallacy += 1
    elif motion_type == 'ambiguous': topic.motion_ambiguous += 1
    elif motion_type == 'inflammatory': topic.motion_inflammatory += 1
    elif motion_type == 'duplicate': topic.motion_duplicate += 1
    elif motion_type == 'false_evidence': topic.motion_false_evidence += 1 
        
    previous_status = topic.status
    topic.save()
    
    if hasattr(topic, 'check_freeze_condition'):
        topic.check_freeze_condition()
        if previous_status != 'FROZEN' and topic.status == 'FROZEN':
            topic.author.reputation -= 10
            topic.author.save()
            messages.warning(request, _("該議題已被爭議凍結，發起人信譽分 -10。"))
            ReputationLog.objects.create(user=topic.author, amount=-10.0, reason="發布的議題觸發大量爭議動議，被強制熔斷", topic_id=topic.id)
            title_snippet = topic.title[:40] + ("..." if len(topic.title) > 40 else "")
            Notification.objects.create(
                user=topic.author,
                category='SYSTEM',
                message=_('🛑 【強制熔斷】您的議題「%(title)s」已被強制凍結且扣除 10 信譽分。') % {'title': title_snippet},
            )
            
    profile.daily_ap -= cost
    profile.save()
    
    MotionRecord.objects.create(user=profile, topic=topic, motion_type=motion_type, reason=reason)
    messages.info(request, _("動議已提交。"))
    return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

@login_required
@transaction.atomic
def submit_relation_motion(request, relation_id):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    if request.method != 'POST':
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

    relation = get_object_or_404(
        Relation.objects.select_for_update().select_related('source__author', 'target__author', 'created_by'),
        pk=relation_id,
    )
    profile = get_and_refresh_profile(request.user)
    profile = UserProfile.objects.select_for_update().get(pk=profile.pk)
    redirect_url = redirect('topic_detail', topic_id=relation.target_id)

    if relation.relation_type not in {'SUPPORT', 'OPPOSE'}:
        messages.error(request, _("只有支持或反對論點連線可以提交與主題無關動議。"))
        return redirect_url
    if relation.status != 'ACTIVE':
        messages.error(request, _("此論點連線目前無法提交新動議。"))
        return redirect_url
    creator = relation.created_by or relation.source.author
    if creator.pk == profile.pk:
        messages.error(request, _("您不能檢舉自己建立的論點連線。"))
        return redirect_url
    if profile.verification_status != 'DEMO_VERIFIED':
        messages.error(request, _("🚫 請先完成 Demo 認證，才能提交司法動議。"))
        return redirect_url
    if profile.reputation < 40:
        messages.error(request, _("🚫 您的信譽分低於 40，已被限制使用「程序性動議」功能。"))
        return redirect_url
    if MotionRecord.objects.filter(
        user=profile,
        target_relation=relation,
        motion_type='off_topic',
    ).exists():
        messages.warning(request, _("您已經檢舉過此論點連線，請勿重複提交。"))
        return redirect_url
    if profile.daily_ap < 2:
        messages.error(request, _("精力值不足！提起動議需要 2 AP。"))
        return redirect_url

    MotionRecord.objects.create(
        user=profile,
        topic=relation.target,
        target_relation=relation,
        motion_type='off_topic',
        reason=request.POST.get('reason', '').strip()[:500],
    )
    profile.daily_ap -= 2
    profile.save(update_fields=['daily_ap'])
    relation.off_topic_motions += 1
    if relation.off_topic_motions >= 5 and relation.status == 'ACTIVE':
        relation.status = 'FROZEN'
        creator.reputation -= 3.0
        creator.save(update_fields=['reputation'])
        ReputationLog.objects.create(
            user=creator,
            amount=-3.0,
            reason=OFF_TOPIC_FREEZE_REASON,
            topic_id=relation.target_id,
        )
        Notification.objects.create(
            user=creator,
            category='SYSTEM',
            message=_('🛑 您的論點連線「%(title)s」已因多次與主題無關檢舉而凍結，信譽分 -3。') % {
                'title': relation.source.title[:40],
            },
        )
        messages.warning(request, _("論點連線已達凍結門檻，已凍結並預扣建立者 3 點信譽分。"))
    relation.save(update_fields=['off_topic_motions', 'status'])
    if relation.created_by_id is None:
        relation.created_by = creator
        relation.save(update_fields=['created_by'])
    messages.info(request, _("與主題無關動議已提交。"))
    return redirect_url


@login_required
@transaction.atomic
def appeal_relation(request, relation_id):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    relation = get_object_or_404(
        Relation.objects.select_for_update().select_related('source__author', 'created_by'),
        pk=relation_id,
    )
    profile = get_and_refresh_profile(request.user)
    profile = UserProfile.objects.select_for_update().get(pk=profile.pk)
    redirect_url = redirect('topic_detail', topic_id=relation.target_id)

    if request.method != 'POST':
        return redirect_url
    if profile.verification_status != 'DEMO_VERIFIED':
        messages.error(request, _("🚫 請先完成 Demo 認證，才能使用司法申訴權。"))
        return redirect_url
    creator = relation.created_by or relation.source.author
    if creator.pk != profile.pk:
        messages.error(request, _("只有論點連線建立者可以提出申訴。"))
        return redirect_url
    if relation.status != 'FROZEN':
        messages.error(request, _("此論點連線目前未被凍結，無需申訴。"))
        return redirect_url

    existing_trial = JuryTrial.objects.filter(
        target_relation=relation,
        status__in=('RECRUITING', 'DELIBERATING'),
    ).first()
    if not existing_trial and profile.daily_ap < 5:
        messages.error(request, _("AP 不足！提交申訴需要 5 AP。"))
        return redirect_url
    trial = existing_trial or JuryTrial.objects.create(
        target_relation=relation,
        status='RECRUITING',
    )
    created = existing_trial is None
    if created:
        profile.daily_ap -= 5
        profile.save(update_fields=['daily_ap'])
    statement = request.POST.get('defendant_statement', '').strip()
    if statement:
        trial.defendant_statement = statement[:5000]
        trial.save(update_fields=['defendant_statement'])
    messages.success(request, _("⚖️ 論點連線申訴已提交，案件已進入眾議庭排隊。"))
    return redirect_url


@login_required
def appeal_topic(request, topic_id):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    if request.method != 'POST': return redirect('topic_detail', topic_id=topic_id)
    topic = get_object_or_404(Topic, pk=topic_id)
    profile = get_and_refresh_profile(request.user)
    
    defendant_statement = request.POST.get('defendant_statement', '').strip()
    
    if profile.verification_status != 'DEMO_VERIFIED':
        messages.error(request, _("🚫 您目前為 Ghost / Unverified 帳戶，無法使用司法申訴權。請先完成 Demo 認證。"))
        return redirect('topic_detail', topic_id=topic.id)
    if topic.author != profile:
        messages.error(request, _("只有發起人可以申訴。"))
        return redirect('topic_detail', topic_id=topic.id)
    if topic.status != 'FROZEN':
        messages.error(request, _("該議題未被凍結。"))
        return redirect('topic_detail', topic_id=topic.id)
    if profile.daily_ap < 5:
        messages.error(request, _("AP 不足！提交申訴需要 5 AP。"))
        return redirect('topic_detail', topic_id=topic.id)
        
    trial, created = JuryTrial.objects.get_or_create(topic=topic, defaults={'status': 'RECRUITING'})
    
    if defendant_statement:
        trial.defendant_statement = defendant_statement
        trial.save()
        
    if not created and trial.status != 'RECRUITING':
         messages.info(request, _("此案已經在審理中。"))
         return redirect('topic_detail', topic_id=topic.id)
         
    profile.daily_ap -= 5
    profile.save()
    messages.success(request, _("⚖️ 申訴已提交 (-5 AP)！案件已進入眾議庭排隊。"))
    return redirect('topic_detail', topic_id=topic.id)

@login_required
def court_index(request):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    profile = get_and_refresh_profile(request.user)
    context = get_base_context(request)
    current_lang = request.LANGUAGE_CODE
    
    query = request.GET.get('q', '').strip()
    sort_by = request.GET.get('sort', 'date') # ✅ 獲取排序參數
    
    concluded_trials = JuryTrial.objects.filter(
        status='CONCLUDED', 
    ).filter(
        Q(topic__language=current_lang) |
        Q(target_relation__target__language=current_lang)
    ).annotate(
        # ✅ 計算該判例的總表態數(熱度)
        review_heat=Count('public_reviews')
    )
    
    if query:
        concluded_trials = concluded_trials.filter(
            Q(topic__title__icontains=query) |
            Q(topic__author__display_id__icontains=query) |
            Q(target_relation__source__title__icontains=query) |
            Q(target_relation__target__title__icontains=query) |
            Q(target_relation__created_by__display_id__icontains=query) |
            Q(target_relation__source__author__display_id__icontains=query) |
            Q(defendant_statement__icontains=query)
        ).distinct()
        
    # ✅ 恢復熱度排序邏輯
    if sort_by == 'heat':
        concluded_trials = concluded_trials.order_by('-review_heat', '-id')
    else:
        concluded_trials = concluded_trials.order_by('-id')
        
    paginator = Paginator(concluded_trials, 10)
    page_number = request.GET.get('page', 1)
    trials_page = paginator.get_page(page_number)
    
    MOTION_LABELS = {
        'fallacy': _('🧠 邏輯謬誤'),
        'ambiguous': _('😶‍🌫️ 定義不清'),
        'inflammatory': _('🔥 情緒引戰'),
        'duplicate': _('♻️ 重複議題'),
        'false_evidence': _('🤥 虛假證據'),
        'off_topic': _('🔗 與主題無關'),
    }

    history = []
    for trial in trials_page:
        topic = _trial_subject_topic(trial)
        trial.display_topic = topic
        trial.relation_parent = trial.target_relation.target if trial.target_relation_id else None
        all_motions = list(_trial_motion_records(trial).select_related('user'))
        for m in all_motions:
            m.display_label = MOTION_LABELS.get(m.motion_type, m.motion_type)
            
        motions_with_reason = [m for m in all_motions if m.reason]
        motions_without_reason = [m for m in all_motions if not m.reason]

        guilty_votes = list(trial.votes.filter(vote='GUILTY').select_related('juror'))
        innocent_votes = list(trial.votes.filter(vote='INNOCENT').select_related('juror'))
        
        # ✅ 獲取公眾覆核數據
        all_reviews = list(trial.public_reviews.select_related('user').all())
        fair_count = sum(1 for r in all_reviews if r.is_fair)
        unfair_reviews = [r for r in all_reviews if not r.is_fair]
 # ... (前面是獲取 all_reviews 等邏輯) ...
        user_has_reviewed = any(r.user == profile for r in all_reviews)

        # 🔥 新增：判斷當前用戶是否為「利益相關者」（被告、原告、陪審員）
        user_is_involved = (
            profile == _trial_defendant(trial) or
            bool(trial.target_relation_id and profile == trial.target_relation.target.author) or
            any(m.user == profile for m in all_motions) or
            any(v.juror == profile for v in guilty_votes) or
            any(v.juror == profile for v in innocent_votes)
        )

        history.append({
            'trial': trial, 
            'topic': topic,
            'defendant': _trial_defendant(trial),
            'motions_with_reason': motions_with_reason,
            'motions_without_reason': motions_without_reason,
            'guilty_votes': guilty_votes,
            'innocent_votes': innocent_votes,
            'fair_count': fair_count,
            'unfair_reviews': unfair_reviews,
            'user_has_reviewed': user_has_reviewed,
            'user_is_involved': user_is_involved, # ✅ 將此變數傳遞給前端
        })
        
    dynamic_threshold = get_jury_threshold()
    can_judge = profile.is_demo_verified and profile.reputation >= dynamic_threshold
    
    today_votes = JuryVote.objects.filter(juror=profile, created_at__date=timezone.now().date()).count()
    context.update({
        'history': history, 
        'trials_page': trials_page,  
        'profile': profile, 
        'dynamic_threshold': dynamic_threshold, 
        'can_judge': can_judge,
        'today_votes': today_votes,
        'remaining_hearings': max(0, 3 - today_votes),
        'can_judge_today': can_judge and today_votes < 3,
        'query': query,
        'sort_by': sort_by # ✅ 傳遞給前端
    })
    return render(request, 'topics/court_index.html', context)


# ✅ 新增：處理公眾對判例的點讚/點踩
@login_required
def review_trial(request, trial_id, review_type):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    if request.method != 'POST': 
        return redirect('courtroom')
        
    profile = get_and_refresh_profile(request.user)
    trial = get_object_or_404(JuryTrial, pk=trial_id)
    
    if profile.verification_status != 'DEMO_VERIFIED':
        messages.error(request, _("🚫 未認證帳戶無法參與公眾覆核。"))
        return redirect('courtroom')

    if trial.status != 'CONCLUDED':
        messages.error(request, _("該案件尚未結案，無法評價。"))
        return redirect('courtroom')

    # 🔥 新增：後端硬防護，嚴禁利益相關者投票
    is_involved = (
        profile == _trial_defendant(trial) or
        bool(trial.target_relation_id and profile == trial.target_relation.target.author) or
        _trial_motion_records(trial).filter(user=profile).exists() or
        trial.votes.filter(juror=profile).exists()
    )
    if is_involved:
        messages.error(request, _("🚫 利益相關者（原告/被告/陪審員）須遵守迴避原則，無法參與該案的公眾覆核。"))
        return redirect('courtroom')
        
    # ... (下方保留原有的 TrialReview 創建邏輯) ...
    from topics.models import TrialReview
    if TrialReview.objects.filter(trial=trial, user=profile).exists():
        messages.warning(request, _("您已經對此判決表態過了。"))
        return redirect('courtroom')
        
    is_fair = (review_type == 'fair')
    TrialReview.objects.create(trial=trial, user=profile, is_fair=is_fair)
    
    messages.success(request, _("表態成功！您的意見已記錄入案宗。"))
    return redirect('courtroom')

@login_required
def court_assign(request):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    profile = get_and_refresh_profile(request.user)
    context = get_base_context(request)
    current_lang = request.LANGUAGE_CODE
    
    dynamic_threshold = get_jury_threshold()
    can_judge = profile.is_demo_verified and profile.reputation >= dynamic_threshold
    
    if profile.verification_status != 'DEMO_VERIFIED':
        context['reason'] = _('您目前為 Ghost / Unverified 帳戶，司法權被暫時剝奪。請先在個人設定中完成 Demo 認證。')
        return render(request, 'topics/court_denied.html', context)

    if not can_judge:
        context['reason'] = _('您目前的信譽分為 %(rep)s。進入眾議庭需要滿足：信譽分達到 60 分，或排名前 30%% (當前動態門檻: %(threshold)s 分)。') % {
            'rep': f"{profile.reputation:.1f}",
            'threshold': f"{dynamic_threshold:.1f}"
        }
        return render(request, 'topics/court_denied.html', context)
        
    if JuryVote.objects.filter(juror=profile, created_at__date=timezone.now().date()).count() >= 3:
        context['reason'] = _('您今日的陪審履職次數已達上限 (3次)。請明天再來。')
        return render(request, 'topics/court_denied.html', context)

    candidates = list(
        JuryTrial.objects.filter(status='RECRUITING')
        .filter(
            Q(topic__language=current_lang) |
            Q(target_relation__target__language=current_lang)
        )
        .select_related('topic', 'target_relation__source', 'target_relation__target', 'target_relation__created_by')
    )
    valid_trials = []
    for candidate in candidates:
        if JuryVote.objects.filter(trial=candidate, juror=profile).exists():
            continue
        if candidate.target_relation_id:
            jury_topic = candidate.target_relation.target
            if is_relation_conflict(profile, candidate.target_relation) or is_conflict(profile, jury_topic):
                continue
        elif not candidate.topic_id or is_conflict(profile, candidate.topic):
            continue
        valid_trials.append(candidate)

    if not valid_trials:
        return render(request, 'topics/court_empty.html', context)

    # Try to find a trial where this user is in the secure selected list (blind assignment)
    selected_trial = None
    selected_assignment = None
    for t in valid_trials:
        # ensure an assignment exists for the trial
        assignment = CaseAssignment.objects.filter(trial=t).order_by('-created_at').first()
        if not assignment:
            # create assignment using secure backend selection
            jury_topic = t.topic or t.target_relation.target
            assignment, selected_ids = select_random_jurors(
                jury_topic,
                target_relation=t.target_relation,
            )
        else:
            selected_ids = assignment.selected_ids()

        if assignment and profile.id in selected_ids:
            selected_trial = t
            selected_assignment = assignment
            break

    if not selected_trial:
        # user wasn't selected in current pools
        context['reason'] = _('目前尚未抽中您出庭，請稍後再試或等待更多案件。')
        return render(request, 'topics/court_empty.html', context)

    subject_topic = _trial_subject_topic(selected_trial)
    motions = _trial_motion_records(selected_trial).select_related('user')
    context['trial'] = selected_trial
    context['motions'] = motions
    context['trial_subject_topic'] = subject_topic
    context['trial_parent_topic'] = (
        selected_trial.target_relation.target if selected_trial.target_relation_id else None
    )
    context['is_relation_trial'] = bool(selected_trial.target_relation_id)
    context['trial_defendant'] = _trial_defendant(selected_trial)
    context['assignment'] = selected_assignment
    # compute anonymized label for current user
    try:
        anon_label = None
        if selected_assignment:
            ids = selected_assignment.selected_ids()
            if profile.id in ids:
                anon_label = f"Juror {ids.index(profile.id)+1}"
        context['anon_label'] = anon_label
    except Exception:
        context['anon_label'] = None
    
    court_similar_topics = []
    if subject_topic.embedding_json:
        try:
            emb = json.loads(subject_topic.embedding_json)
            sims = find_similar_topics(emb, threshold=0.80, language=current_lang)
            court_similar_topics = [s for s in sims if s['topic'].id != subject_topic.id]
        except: pass
            
    context['court_similar_topics'] = court_similar_topics
    return render(request, 'topics/court_vote.html', context)

@login_required
@transaction.atomic
def jury_vote(request, trial_id):
    blocked = _phase_blocked_response(request)
    if blocked:
        return blocked
    if request.method != 'POST': return redirect('courtroom')
    trial = get_object_or_404(
        JuryTrial.objects.select_for_update(),
        pk=trial_id,
    )

    if trial.status != 'RECRUITING':
        messages.error(request, _("此案件目前不接受陪審投票。"))
        return redirect('courtroom')

    profile = get_and_refresh_profile(request.user)
    profile = UserProfile.objects.select_for_update().get(pk=profile.pk)
    
    if profile.verification_status != 'DEMO_VERIFIED':
        messages.error(request, _("🚫 您目前為 Ghost / Unverified 帳戶，無司法投票權。"))
        return redirect('courtroom')

    today_votes = JuryVote.objects.filter(
        juror=profile,
        created_at__date=timezone.now().date(),
    ).count()
    if today_votes >= 3:
        messages.error(request, _("您今日的陪審履職次數已達上限 (3次)。請明天再來。"))
        return redirect('courtroom')

    # ensure the juror is part of the current assignment for this trial
    latest_assignment = CaseAssignment.objects.filter(trial=trial).order_by('-created_at').first()
    if not latest_assignment:
        messages.error(request, _("該案件尚未完成陪審員抽籤，無法投票。"))
        return redirect('courtroom')

    selected_ids = latest_assignment.selected_ids()
    if profile.id not in selected_ids:
        messages.error(request, _("您並非此案被抽中的陪審員，無法投票。"))
        return redirect('courtroom')

    if JuryVote.objects.filter(trial=trial, juror=profile).exists():
        messages.error(request, _("您已經對此案投過票了。"))
        return redirect('courtroom')
    if trial.target_relation_id:
        if (
            is_relation_conflict(profile, trial.target_relation) or
            is_conflict(profile, trial.target_relation.target)
        ):
            messages.error(request, _("您與此案存在利益關係，無法擔任陪審員。"))
            return redirect('courtroom')
    elif trial.topic_id and is_conflict(profile, trial.topic):
        messages.error(request, _("您與此案存在利益關係，無法擔任陪審員。"))
        return redirect('courtroom')
        
    vote_val = request.POST.get('vote')
    comment = request.POST.get('comment', '').strip()[:500]
    
    if vote_val in ['GUILTY', 'INNOCENT']:
        v = JuryVote.objects.create(trial=trial, juror=profile, vote=vote_val, comment=comment)

        # create audit entry for the vote (store anonymized juror label)
        try:
            anon_label = None
            if latest_assignment:
                ids = latest_assignment.selected_ids()
                if profile.id in ids:
                    anon_label = f"Juror {ids.index(profile.id)+1}"
            ballot_payload = json.dumps({
                'trial_id': trial.id,
                'assignment_id': latest_assignment.assignment_id if latest_assignment else None,
                'anonymized_juror': anon_label,
                'vote': vote_val,
                'comment': comment,
            })
            ballot_hash = hashlib.sha256((ballot_payload + str(timezone.now().timestamp())).encode()).hexdigest()
            CaseAuditLog.objects.create(trial=trial, event_type='vote_cast', payload=ballot_payload, event_hash=ballot_hash)
        except Exception:
            pass

        profile.daily_ap += 2
        profile.save()
        if trial.votes.count() >= trial.required_jurors:
            settle_trial(trial)
        messages.success(request, _("判決已提交！感謝您維護社區正義，獎勵 2 AP。"))
    return redirect('courtroom')