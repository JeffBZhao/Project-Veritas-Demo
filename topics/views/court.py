from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseRedirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from django.db.models import Q
from django.core.paginator import Paginator
from django.db.models import Q, Count  # ✅ 確保引入了 Count
import random
import json

from django.utils.translation import gettext as _
from topics.models import Topic, VoteRecord, MotionRecord, JuryTrial, JuryVote, Notification, ReputationLog, UserProfile
from topics.ai_utils import find_similar_topics
from .users import get_and_refresh_profile, get_base_context

def get_jury_threshold():
    total_users = UserProfile.objects.count()
    if total_users == 0: return 60.0
    top_30_index = max(0, int(total_users * 0.3) - 1)
    try:
        dynamic_threshold = UserProfile.objects.order_by('-reputation')[top_30_index].reputation
        return max(50.1, dynamic_threshold)
    except:
        return 60.0

def settle_trial(trial):
    trial.status = 'CONCLUDED'
    guilty_votes = trial.votes.filter(vote='GUILTY').count()
    innocent_votes = trial.votes.filter(vote='INNOCENT').count()
    topic = trial.topic
    title_snippet = topic.title[:40] + ("..." if len(topic.title) > 40 else "")

    if guilty_votes > innocent_votes:
        trial.verdict = 'GUILTY'
        topic.status = 'DISPROVEN' 
        topic.save()

        voters = VoteRecord.objects.filter(topic=topic).exclude(user=topic.author)
        for v in voters:
            v.user.reputation -= 1.0
            v.user.save()
            Notification.objects.create(user=v.user, message=f"⚖️ 【连坐扣分】您曾支持的議題「{title_snippet}」被法庭裁定違規。信譽分 -1.0。")
            ReputationLog.objects.create(user=v.user, amount=-1.0, reason="支持的觀點被法庭判定違規 (連坐)", topic_id=topic.id)

        motioners = MotionRecord.objects.filter(topic=topic)
        for m in motioners:
            m.user.reputation += 1.0
            m.user.save()
            Notification.objects.create(user=m.user, message=f"🎖️ 【舉報成功】您舉報的議題「{title_snippet}」被裁定違規。信譽分 +1.0。")

        Notification.objects.create(user=topic.author, message=f"❌ 【申訴駁回】您的議題「{title_snippet}」被維持凍結，請謹慎發言。")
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
        Notification.objects.create(user=topic.author, message=f"🎉 【沉冤昭雪】您的議題「{title_snippet}」已獲平反！信譽分恢復 +10.0，退還 5 AP。")
        ReputationLog.objects.filter(user=topic.author, topic_id=topic.id, amount=-10.0).delete()

        motioners = MotionRecord.objects.filter(topic=topic)
        for m in motioners:
            m.user.reputation -= 5.0 
            m.user.save()
            Notification.objects.create(user=m.user, message=f"⚠️ 【惡意舉報】您舉報的議題「{title_snippet}」被法庭裁定合規。信譽分 -5.0。")
            ReputationLog.objects.create(user=m.user, amount=-5.0, reason="惡意提請動議，干擾社區秩序", topic_id=topic.id)

        voters = VoteRecord.objects.filter(topic=topic).exclude(user=topic.author)
        for v in voters:
            Notification.objects.create(user=v.user, message=f"🛡️ 【虛驚一場】您支持的議題「{title_snippet}」已勝訴並解凍。")
    trial.save()

@login_required
def submit_motion(request, topic_id, motion_type):
    if request.method != 'POST': return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    
    topic = get_object_or_404(Topic, pk=topic_id)
    profile = get_and_refresh_profile(request.user)
    reason = request.POST.get('reason', '').strip()[:500]
    
    if topic.status in ['FROZEN', 'DISPROVEN']:
        messages.error(request, "⚠️ 該議題已被凍結或判為違規，無法繼續提起動議。")
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
        
    try:
        if topic.jurytrial.verdict == 'INNOCENT':
            messages.error(request, "🛡️ 此議題已在眾議庭中勝訴並獲得「社區豁免權」，無法再次被舉報。")
            return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    except JuryTrial.DoesNotExist: pass
    
    if profile.reputation < 40:
        messages.error(request, "🚫 您的信譽分低於 40，已被限制使用「程序性動議」功能。")
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
        
    if MotionRecord.objects.filter(user=profile, topic=topic, motion_type=motion_type).exists():
        messages.warning(request, f"您已經提交過該動議，請勿重複提交。")
        return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))
    
    cost = 2
    if profile.daily_ap < cost:
        messages.error(request, f"精力值不足！提起動議需要 {cost} AP。")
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
            messages.warning(request, f"該議題已被爭議凍結，發起人信譽分 -10。")
            ReputationLog.objects.create(user=topic.author, amount=-10.0, reason="發布的議題觸發大量爭議動議，被強制熔斷", topic_id=topic.id)
            title_snippet = topic.title[:40] + ("..." if len(topic.title) > 40 else "")
            Notification.objects.create(user=topic.author, category='SYSTEM', message=f"🛑 【強制熔斷】您的議題「{title_snippet}」已被強制凍結且扣除 10 信譽分。")
            
    profile.daily_ap -= cost
    profile.save()
    
    MotionRecord.objects.create(user=profile, topic=topic, motion_type=motion_type, reason=reason)
    messages.info(request, "動議已提交。")
    return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

@login_required
def appeal_topic(request, topic_id):
    if request.method != 'POST': return redirect('topic_detail', topic_id=topic_id)
    topic = get_object_or_404(Topic, pk=topic_id)
    profile = get_and_refresh_profile(request.user)
    
    defendant_statement = request.POST.get('defendant_statement', '').strip()
    
    if topic.author != profile:
        messages.error(request, "只有發起人可以申訴。")
        return redirect('topic_detail', topic_id=topic.id)
    if topic.status != 'FROZEN':
        messages.error(request, "該議題未被凍結。")
        return redirect('topic_detail', topic_id=topic.id)
    if profile.daily_ap < 5:
        messages.error(request, "AP 不足！提交申訴需要 5 AP。")
        return redirect('topic_detail', topic_id=topic.id)
        
    trial, created = JuryTrial.objects.get_or_create(topic=topic, defaults={'status': 'RECRUITING'})
    
    if defendant_statement:
        trial.defendant_statement = defendant_statement
        trial.save()
        
    if not created and trial.status != 'RECRUITING':
         messages.info(request, "此案已經在審理中。")
         return redirect('topic_detail', topic_id=topic.id)
         
    profile.daily_ap -= 5
    profile.save()
    messages.success(request, "⚖️ 申訴已提交 (-5 AP)！案件已進入眾議庭排隊。")
    return redirect('topic_detail', topic_id=topic.id)

@login_required
def court_index(request):
    profile = get_and_refresh_profile(request.user)
    context = get_base_context(request)
    current_lang = request.LANGUAGE_CODE
    
    query = request.GET.get('q', '').strip()
    sort_by = request.GET.get('sort', 'date') # ✅ 獲取排序參數
    
    concluded_trials = JuryTrial.objects.filter(
        status='CONCLUDED', 
        topic__language=current_lang
    ).annotate(
        # ✅ 計算該判例的總表態數(熱度)
        review_heat=Count('public_reviews')
    )
    
    if query:
        concluded_trials = concluded_trials.filter(
            Q(topic__title__icontains=query) |
            Q(topic__author__display_id__icontains=query) |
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
        'fallacy': '🧠 邏輯謬誤',
        'ambiguous': '😶‍🌫️ 定義不清',
        'inflammatory': '🔥 情緒引戰',
        'duplicate': '♻️ 重複議題',
        'false_evidence': '🤥 虛假證據',
    }

    history = []
    for trial in trials_page:
        topic = trial.topic
        
        all_motions = list(MotionRecord.objects.filter(topic=topic).select_related('user'))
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
            profile == topic.author or
            any(m.user == profile for m in all_motions) or
            any(v.juror == profile for v in guilty_votes) or
            any(v.juror == profile for v in innocent_votes)
        )

        history.append({
            'trial': trial, 
            'topic': topic,
            'defendant': topic.author,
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
    can_judge = profile.reputation >= 60 or (profile.reputation >= dynamic_threshold and profile.reputation > 50)
    
    context.update({
        'history': history, 
        'trials_page': trials_page,  
        'profile': profile, 
        'dynamic_threshold': dynamic_threshold, 
        'can_judge': can_judge,
        'query': query,
        'sort_by': sort_by # ✅ 傳遞給前端
    })
    
    today_votes = JuryVote.objects.filter(juror=profile, created_at__date=timezone.now().date()).count()
    context['today_votes'] = today_votes
    context['can_judge_today'] = can_judge and today_votes < 3
    return render(request, 'topics/court_index.html', context)


# ✅ 新增：處理公眾對判例的點讚/點踩
@login_required
def review_trial(request, trial_id, review_type):
    if request.method != 'POST': 
        return redirect('courtroom')
        
    profile = get_and_refresh_profile(request.user)
    trial = get_object_or_404(JuryTrial, pk=trial_id)
    
    if trial.status != 'CONCLUDED':
        messages.error(request, "該案件尚未結案，無法評價。")
        return redirect('courtroom')

    # 🔥 新增：後端硬防護，嚴禁利益相關者投票
    is_involved = (
        profile == trial.topic.author or
        trial.topic.motionrecord_set.filter(user=profile).exists() or
        trial.votes.filter(juror=profile).exists()
    )
    if is_involved:
        messages.error(request, "🚫 利益相關者（原告/被告/陪審員）須遵守迴避原則，無法參與該案的公眾覆核。")
        return redirect('courtroom')
        
    # ... (下方保留原有的 TrialReview 創建邏輯) ...
    from topics.models import TrialReview
    if TrialReview.objects.filter(trial=trial, user=profile).exists():
        messages.warning(request, "您已經對此判決表態過了。")
        return redirect('courtroom')
        
    is_fair = (review_type == 'fair')
    TrialReview.objects.create(trial=trial, user=profile, is_fair=is_fair)
    
    messages.success(request, "表態成功！您的意見已記錄入案宗。")
    return redirect('courtroom')

@login_required
def court_assign(request):
    profile = get_and_refresh_profile(request.user)
    context = get_base_context(request)
    current_lang = request.LANGUAGE_CODE
    
    dynamic_threshold = get_jury_threshold()
    can_judge = profile.reputation >= 60 or (profile.reputation >= dynamic_threshold and profile.reputation > 50)
    
    if not can_judge:
        context['reason'] = _('您目前的信譽分為 %(rep)s。進入眾議庭需要滿足：信譽分達到 60 分，或排名前 30%% (當前動態門檻: %(threshold)s 分)。') % {
            'rep': f"{profile.reputation:.1f}",
            'threshold': f"{dynamic_threshold:.1f}"
        }
        return render(request, 'topics/court_denied.html', context)
        
    if JuryVote.objects.filter(juror=profile, created_at__date=timezone.now().date()).count() >= 3:
        context['reason'] = _('您今日的陪審履職次數已達上限 (3次)。請明天再來。')
        return render(request, 'topics/court_denied.html', context)

    candidates = JuryTrial.objects.filter(status='RECRUITING', topic__language=current_lang)
    valid_trials = [t for t in candidates if t.topic.author != profile and not JuryVote.objects.filter(trial=t, juror=profile).exists()]
    
    if not valid_trials: return render(request, 'topics/court_empty.html', context)
    
    selected_trial = random.choice(valid_trials)
    
    motions = MotionRecord.objects.filter(topic=selected_trial.topic).select_related('user')
    context['trial'] = selected_trial
    context['motions'] = motions
    
    court_similar_topics = []
    if selected_trial.topic.embedding_json:
        try:
            emb = json.loads(selected_trial.topic.embedding_json)
            sims = find_similar_topics(emb, threshold=0.80, language=current_lang)
            court_similar_topics = [s for s in sims if s['topic'].id != selected_trial.topic.id]
        except: pass
            
    context['court_similar_topics'] = court_similar_topics
    return render(request, 'topics/court_vote.html', context)

@login_required
def jury_vote(request, trial_id):
    if request.method != 'POST': return redirect('courtroom')
    profile = get_and_refresh_profile(request.user)
    trial = get_object_or_404(JuryTrial, pk=trial_id)
    
    if JuryVote.objects.filter(trial=trial, juror=profile).exists():
        messages.error(request, "您已經對此案投過票了。")
        return redirect('courtroom')
        
    vote_val = request.POST.get('vote')
    comment = request.POST.get('comment', '').strip()[:500]
    
    if vote_val in ['GUILTY', 'INNOCENT']:
        JuryVote.objects.create(trial=trial, juror=profile, vote=vote_val, comment=comment)
        profile.daily_ap += 2
        profile.save()
        if trial.votes.count() >= trial.required_jurors:
            settle_trial(trial)
        messages.success(request, "判決已提交！感謝您維護社區正義，獎勵 2 AP。")
    return redirect('courtroom')