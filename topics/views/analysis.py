import json

from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.translation import gettext as _

from topics.ai_utils import create_analysis_record, match_argument_nodes_to_topics, normalize_analysis_language
from topics.models import ArgumentNode, ArticleAnalysis, Topic
from topics.views.users import get_and_refresh_profile

AI_LIMIT_PER_DAY = 10


def _build_reasoning_chains(analysis):
    dag = analysis.dag_json or {}
    nodes = dag.get('nodes') or []
    if not isinstance(nodes, list) or not nodes:
        return []

    by_id = {}
    child_map = {}
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get('id'))
        if node_id and node_id != 'None':
            by_id[node_id] = node
        parent_id = node.get('parent_id')
        if parent_id is not None:
            child_map.setdefault(str(parent_id), []).append(node_id)

    root_ids = []
    seen_children = set(child_map.keys())
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get('id'))
        if node.get('parent_id') is None and node_id not in seen_children:
            root_ids.append(node_id)
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get('id'))
        if node.get('parent_id') is None and node_id not in root_ids:
            root_ids.append(node_id)

    chains = []
    for root_id in root_ids[:3]:
        root = by_id.get(root_id)
        if not root:
            continue
        current = [root]
        queue = [root_id]
        seen = set()
        while queue:
            current_id = queue.pop(0)
            if current_id in seen:
                continue
            seen.add(current_id)
            for child_id in child_map.get(current_id, []):
                child = by_id.get(str(child_id))
                if child:
                    current.append(child)
                    queue.append(str(child_id))

        premises = []
        for node in current[1:]:
            text = str(node.get('node_text') or '').strip()
            if text:
                premises.append(text)

        conclusion = str(root.get('node_text') or '').strip() or analysis.original_title or _('結論')
        gate = 'AND'
        for node in nodes:
            if isinstance(node, dict) and node.get('parent_id') == root_id and str(node.get('relation_type') or '').upper() == 'OR':
                gate = 'OR'
                break
        if premises:
            chains.append({
                'conclusion': conclusion,
                'premises': premises[:3],
                'gate': gate,
                'formula': f"{(' + '.join(premises[:2]))} = {conclusion}" if len(premises) <= 2 else f"{(' + '.join(premises[:2]))} + ... = {conclusion}",
            })
        else:
            chains.append({
                'conclusion': conclusion,
                'premises': [],
                'gate': gate,
                'formula': conclusion,
            })
    return chains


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

    public_analyses = ArticleAnalysis.objects.filter(
        is_public=True,
        language=request.LANGUAGE_CODE,
    ).order_by('-view_count', '-created_at')

    return render(request, 'topics/analysis_home.html', {
        'public_analyses': public_analyses,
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
    if int(profile.daily_ai_count or 0) >= AI_LIMIT_PER_DAY:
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

    profile.daily_ai_count = int(profile.daily_ai_count or 0) + 1
    profile.save(update_fields=['daily_ai_count'])

    requested_language = normalize_analysis_language(getattr(request, 'LANGUAGE_CODE', 'zh-hant'))
    analysis = create_analysis_record(
        user=request.user,
        title=(payload.get('title') or _('未命名論證樹')).strip()[:500],
        text=text,
        source_url=(payload.get('source_url') or '').strip(),
        language=requested_language,
    )

    return JsonResponse({
        'id': str(analysis.id),
        'status': analysis.status,
        'title': analysis.original_title,
        'dag_json': analysis.dag_json,
        'root_summary': analysis.root_summary,
        'conclusion_status': analysis.conclusion_status,
    })


def logic_lab_detail(request, analysis_id):
    analysis = get_object_or_404(ArticleAnalysis, pk=analysis_id)
    user_id = getattr(request.user, 'id', None)

    if analysis.user_id != user_id and not analysis.is_public:
        return render(request, 'topics/analysis_detail.html', {'access_denied': True}, status=403)

    analysis.view_count = int(analysis.view_count or 0) + 1
    analysis.save(update_fields=['view_count'])

    reasoning_chains = _build_reasoning_chains(analysis)
    node_topic_states = _build_node_topic_states(analysis)

    return render(request, 'topics/analysis_detail.html', {
        'analysis': analysis,
        'is_owner': bool(user_id) and analysis.user_id == user_id,
        'access_denied': False,
        'reasoning_chains': reasoning_chains,
        'analysis_topic': analysis.topic,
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
def logic_lab_make_public(request, analysis_id):
    analysis = get_object_or_404(ArticleAnalysis, pk=analysis_id)
    if analysis.user_id != request.user.id:
        return JsonResponse({'error': _('僅提交者可公開此報告。')}, status=403)

    analysis.is_public = True
    analysis.save(update_fields=['is_public'])
    return JsonResponse({'status': 'ok', 'is_public': True, 'id': str(analysis.id)})
