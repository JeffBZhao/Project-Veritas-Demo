import json

from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Count, F, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from topics.ai_utils import create_analysis_record, match_argument_nodes_to_topics, normalize_analysis_language
from topics.models import ArgumentNode, ArticleAnalysis, Topic
from topics.views.users import get_and_refresh_profile

AI_LIMIT_PER_DAY = 10


def _topic_consensus_state(topic):
    support_votes = int(getattr(topic, 'community_support_votes', 0) or 0)
    oppose_votes = int(topic.downvotes or 0)
    total_votes = support_votes + oppose_votes
    support_percentage = round(support_votes * 100 / total_votes) if total_votes else 0

    if topic.status == 'DISPROVEN':
        state = 'FALSE'
        label = _('已證偽 / 熔斷')
    elif topic.status == 'FROZEN':
        state = 'UNKNOWN'
        label = _('爭議中')
    elif support_votes > oppose_votes:
        state = 'TRUE'
        label = _('已證實 / 支持率 %(percentage)s%%') % {'percentage': support_percentage}
    elif oppose_votes > support_votes:
        state = 'FALSE'
        label = _('社區主流反對 / 熔斷')
    else:
        state = 'UNKNOWN'
        label = _('討論中')

    return {
        'topic_id': topic.pk,
        'topic_title': topic.title,
        'topic_url': reverse('topic_detail', args=[topic.pk]),
        'state': state,
        'label': label,
        'support_percentage': support_percentage,
        'support_votes': support_votes,
        'oppose_votes': oppose_votes,
    }


def _build_node_topic_states(analysis):
    match_argument_nodes_to_topics(analysis)
    argument_nodes = list(
        ArgumentNode.objects.filter(analysis=analysis)
        .select_related('matched_topic')
        .order_by('order', 'id')
    )
    topic_ids = {
        node.matched_topic_id
        for node in argument_nodes
        if node.matched_topic_id
    }
    topics = Topic.objects.filter(pk__in=topic_ids).annotate(
        community_support_votes=Count(
            'voterecord',
            filter=~Q(voterecord__user_id=F('author_id')),
        )
    )
    topic_states = {topic.pk: _topic_consensus_state(topic) for topic in topics}

    return {
        str(node.node_id): topic_states.get(node.matched_topic_id, {
            'state': 'UNKNOWN',
            'label': _('尚無相關議題'),
            'topic_url': '',
            'topic_title': '',
            'topic_id': None,
            'support_percentage': 0,
            'support_votes': 0,
            'oppose_votes': 0,
        })
        for node in argument_nodes
    }


def logic_lab(request):
    if request.user.is_authenticated:
        profile = get_and_refresh_profile(request.user)
        remaining_quota = max(0, AI_LIMIT_PER_DAY - int(profile.daily_ai_count or 0))
    else:
        profile = None
        remaining_quota = AI_LIMIT_PER_DAY

    public_candidates = ArticleAnalysis.objects.filter(
        is_public=True,
        status='COMPLETED',
        language=request.LANGUAGE_CODE,
    ).exclude(dag_json__isnull=True).order_by('-view_count', '-created_at')
    public_analyses = [
        analysis for analysis in public_candidates
        if analysis.is_analysis_successful
    ]
    my_analyses = (
        ArticleAnalysis.objects.filter(user=request.user).order_by('-created_at')
        if request.user.is_authenticated else ArticleAnalysis.objects.none()
    )

    return render(request, 'topics/analysis_home.html', {
        'public_analyses': public_analyses,
        'my_analyses': my_analyses,
        'remaining_quota': remaining_quota,
        'ai_limit_per_day': AI_LIMIT_PER_DAY,
        'profile': profile,
    })


@login_required
def logic_lab_form(request):
    profile = get_and_refresh_profile(request.user)
    remaining_quota = max(0, AI_LIMIT_PER_DAY - int(profile.daily_ai_count or 0))
    return render(request, 'topics/analysis_lab.html', {
        'remaining_quota': remaining_quota,
        'ai_limit_per_day': AI_LIMIT_PER_DAY,
        'logic_lab_i18n': {
            'loading': _('正在進行邏輯解剖，請耐心等待 (約需 10-20 秒)...'),
            'empty_text': _('請提供需要解剖的文章正文。'),
            'request_failed': _('請求失敗（HTTP %(status)s），請稍後再試。'),
            'missing_id': _('伺服器未返回分析 ID，請稍後再試。'),
            'network_error': _('網路錯誤，請檢查連線後重試。'),
        },
    })


@login_required
def logic_lab_api(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    profile = get_and_refresh_profile(request.user)
    user_api_key = request.headers.get('X-User-OpenRouter-Key')
    if not user_api_key and int(profile.daily_ai_count or 0) >= AI_LIMIT_PER_DAY:
        return JsonResponse({
            'error': _('今日可用次數已用盡，剩餘 %(remaining)s 次。') % {
                'remaining': max(0, AI_LIMIT_PER_DAY - int(profile.daily_ai_count or 0)),
            },
        }, status=429)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)

    text = (payload.get('text') or '').strip()
    if not text:
        return JsonResponse({'error': 'Please provide a text payload.'}, status=400)

    if not user_api_key:
        profile.daily_ai_count = int(profile.daily_ai_count or 0) + 1
        profile.save(update_fields=['daily_ai_count'])

    requested_language = normalize_analysis_language(getattr(request, 'LANGUAGE_CODE', 'zh-hant'))
    analysis = create_analysis_record(
        user=request.user,
        title=(payload.get('title') or '').strip()[:500],
        text=text,
        source_url=(payload.get('source_url') or '').strip(),
        language=requested_language,
        user_api_key=user_api_key,
        model=(
            str(
                request.headers.get('X-User-OpenRouter-Model')
                or payload.get('model')
                or 'openai/gpt-4o'
            ).strip()[:120]
            if user_api_key else None
        ),
    )

    response_data = {
        'id': str(analysis.id),
        'status': analysis.status,
        'title': analysis.original_title,
        'dag_json': analysis.dag_json,
        'root_summary': analysis.root_summary,
        'conclusion_status': analysis.conclusion_status,
    }
    if analysis.is_analysis_failed:
        response_data['error'] = (analysis.dag_json or {}).get('error') or _('分析未能完成，請稍後再試。')
        return JsonResponse(response_data, status=502)
    return JsonResponse(response_data)


def logic_lab_detail(request, analysis_id):
    analysis = get_object_or_404(ArticleAnalysis, pk=analysis_id)
    is_owner = request.user.is_authenticated and analysis.user_id == request.user.id

    if (not analysis.is_public or analysis.is_analysis_failed) and not is_owner:
        return render(request, 'topics/analysis_detail.html', {'access_denied': True}, status=403)

    analysis.view_count = int(analysis.view_count or 0) + 1
    analysis.save(update_fields=['view_count'])

    node_topic_states = _build_node_topic_states(analysis)

    return render(request, 'topics/analysis_detail.html', {
        'analysis': analysis,
        'is_owner': is_owner,
        'access_denied': False,
        'node_topic_states': node_topic_states,
        'logic_i18n': {
            'collapse_text': _('📄 收起完整文本'),
            'expand_text': _('📄 展開查看完整文本'),
            'graph_load_failed': _('圖譜佈局載入失敗，請重新整理頁面或稍後再試。'),
            'graph_layout_failed': _('圖譜佈局失敗，請稍後再試。'),
            'discussion_details': _('查看討論詳情 →'),
            'create_topic': _('+ 一鍵創建議題'),
            'argument': _('論點'),
            'separator': _('；'),
            'upstream_failed': _('上游論點失效 / 熔斷'),
            'no_related_topic': _('尚無相關議題'),
            'and_group': _('AND（須同時成立）'),
            'or_group': _('OR（任一成立即可）'),
            'confirm_publish': _('確定要將此報告設為公開嗎？\n\n公開後，任何登錄用戶均可瀏覽全文與邏輯圖譜，且此操作不可撤銷。'),
        },
    })


@login_required
@require_POST
def logic_lab_make_public(request, analysis_id):
    analysis = get_object_or_404(ArticleAnalysis, pk=analysis_id)
    if analysis.user_id != request.user.id:
        return JsonResponse({'error': _('僅提交者可公開此報告。')}, status=403)

    if not analysis.is_analysis_successful:
        return JsonResponse({'error': _('解剖失敗，無法公開此報告。')}, status=400)

    analysis.is_public = True
    analysis.save(update_fields=['is_public'])
    messages.success(request, _('報告已公開。'))
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok', 'is_public': True, 'id': str(analysis.id)})

    next_url = request.POST.get('next', '')
    if not url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        next_url = reverse('logic_lab_detail', args=[analysis.id])
    return redirect(next_url)
