from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth import login
from django.contrib import messages
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from datetime import timedelta
from topics.models import UserProfile, SitePhaseConfig

from topics.models import (
    ArticleAnalysis,
    UserProfile,
    Notification,
    Topic,
    VoteRecord,
    NameHistory,
    ReputationLog,
    UserPostRegionLog,
)
from topics.forms import ProfileSettingsForm

# === 全局輔助函數 ===
def get_and_refresh_profile(user):
    profile, created = UserProfile.objects.get_or_create(user=user, defaults={'display_id': user.username})
    if not profile.display_id:
        profile.display_id = user.username
    if not profile.verification_status:
        profile.verification_status = 'UNVERIFIED'
    profile.refresh_ap_if_needed()
    return profile

def get_unread_notif_count(profile):
    if profile:
        return Notification.objects.filter(user=profile, is_read=False).count()
    return 0

def get_recent_post_regions(profile):
    cutoff = timezone.now() - timedelta(days=180)
    codes = list(
        UserPostRegionLog.objects
        .filter(user=profile, created_at__gte=cutoff)
        .exclude(country_code='UNKNOWN')
        .values_list('country_code', flat=True)
        .distinct()
        .order_by('country_code')
    )
    if not codes:
        return {'codes': [], 'multiple': False, 'unknown': True}
    return {'codes': codes, 'multiple': len(codes) > 1, 'unknown': False}


def get_base_context(request):
    context = {'user_ap': 0, 'unread_notifs': 0}
    if request.user.is_authenticated:
        profile = get_and_refresh_profile(request.user)
        context['user_ap'] = profile.daily_ap
        context['unread_notifs'] = get_unread_notif_count(profile)
    return context

# === 用戶視圖 ===
@login_required
def notifications(request):
    profile = get_and_refresh_profile(request.user)
    notifs = Notification.objects.filter(user=profile).order_by('-created_at')
    notifs.update(is_read=True)
    context = get_base_context(request)
    context['notifs'] = notifs
    return render(request, 'topics/notifications.html', context)

def signup(request):
    context = get_base_context(request)
    if request.method == 'POST':
        form = UserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            is_pioneer = SitePhaseConfig.current().phase == 'PIONEER'
            UserProfile.objects.create(
                user=user,
                display_id=user.username,
                reputation=50,
                daily_ap=30 if is_pioneer else 10,
                is_pioneer=is_pioneer,
            )
            login(request, user)
            return redirect('index')
    else: form = UserCreationForm()
    context['form'] = form
    return render(request, 'registration/signup.html', context)

@login_required
def profile(request):
    profile_obj = get_and_refresh_profile(request.user)
    my_topics = Topic.objects.filter(author=profile_obj).order_by('-created_at')
    upvoted_topics = [record.topic for record in VoteRecord.objects.filter(user=profile_obj).select_related('topic').order_by('-created_at')]
    context = get_base_context(request)
    name_history = profile_obj.name_history.all()
    
    context.update({
        'profile': profile_obj, 
        'name_history': name_history,
        'my_topics': my_topics, 
        'my_analyses': ArticleAnalysis.objects.filter(user=request.user).order_by('-created_at'),
        'topic_count': my_topics.count(), 
        'upvoted_topics': upvoted_topics,
        'recent_post_regions': get_recent_post_regions(profile_obj),
    })
    return render(request, 'topics/profile.html', context)

@login_required
def profile_settings(request):
    profile_obj = get_and_refresh_profile(request.user)
    can_change_name = True
    days_left = 0
    
    if profile_obj.last_name_change:
        time_since_change = timezone.now() - profile_obj.last_name_change
        if time_since_change < timedelta(days=30):
            can_change_name = False
            days_left = 30 - time_since_change.days

    if request.method == 'POST':
        old_name = str(profile_obj.display_id)
        form = ProfileSettingsForm(request.POST, instance=profile_obj)
        if form.is_valid():
            new_name = form.cleaned_data['display_id']
            if new_name != old_name:
                if not can_change_name:
                    messages.error(
                        request,
                        _("🚫 修改失敗：您在 %(days)s 天後才能再次修改暱稱。") % {'days': days_left},
                    )
                    return redirect('profile_settings')
                
                NameHistory.objects.create(user=profile_obj, old_name=old_name)
                profile_obj.last_name_change = timezone.now()
                profile_obj.save() 
                form.save()
                messages.success(request, _("⚙️ 暱稱修改成功！之前的名字已歸入曾用名檔案。"))
                return redirect('profile')
            else:
                form.save()
                messages.success(request, _("⚙️ 設置已保存。"))
                return redirect('profile')
    else:
        form = ProfileSettingsForm(instance=profile_obj)
        
    context = get_base_context(request)
    context.update({'form': form, 'can_change_name': can_change_name, 'days_left': days_left, 'profile': profile_obj})
    return render(request, 'topics/settings.html', context)

@login_required
def verify_demo_account(request):
    profile = UserProfile.objects.filter(user=request.user).first()
    if profile and profile.is_demo_verified:
        messages.info(request, _("您的帳戶已完成 Demo 認證。"))
        return redirect('profile_settings')

    profile = get_and_refresh_profile(request.user)
    if request.method != 'POST':
        return redirect('profile_settings')

    agreed = request.POST.get('agree_demo_terms') == 'on'
    if not agreed:
        messages.error(request, _("⚠️ 請先勾選同意 Demo 認證聲明。"))
        return redirect('profile_settings')

    profile.verification_status = 'DEMO_VERIFIED'
    profile.agreed_demo_terms = True
    profile.verification_accepted_at = timezone.now()
    profile.reputation = max(profile.reputation, 50.0)
    profile.daily_ap = max(profile.daily_ap, 10)
    profile.save()
    messages.success(request, _("✅ Demo 認證已生效，您的帳戶已轉為已驗證狀態。"))
    return redirect('profile_settings')

def public_profile(request, display_id):
    try:
        target_profile = get_object_or_404(UserProfile, pk=int(display_id))
    except (TypeError, ValueError):
        target_profile = get_object_or_404(UserProfile, display_id=display_id)
    penalty_logs = target_profile.rep_logs.filter(amount__lte=0).order_by('-created_at')
    total_topics = Topic.objects.filter(author=target_profile).count()
    disproven_topics = Topic.objects.filter(author=target_profile, status='DISPROVEN').count()
    name_history = target_profile.name_history.all()
    
    context = get_base_context(request)
    context.update({
        'target': target_profile,
        'name_history': name_history,
        'public_analyses': ArticleAnalysis.objects.filter(
            user=target_profile.user,
            is_public=True,
        ).order_by('-created_at'),
        'penalty_logs': penalty_logs,
        'stats': {'total_topics': total_topics, 'disproven_topics': disproven_topics},
        'recent_post_regions': get_recent_post_regions(target_profile),
    })
    return render(request, 'topics/public_profile.html', context)


@never_cache
def openrouter_callback(request):
    response = render(request, 'topics/openrouter_callback.html')
    response['Referrer-Policy'] = 'no-referrer'
    return response
