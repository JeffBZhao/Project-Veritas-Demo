from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponseRedirect
from django.db.models import Sum, Count, F, Q
from django.db import transaction, IntegrityError
from django.db.models.functions import Coalesce
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.utils.translation import gettext as _
from django.utils import timezone
import json
import os
import re

from topics.models import (
    ArgumentNode,
    Topic,
    Relation,
    SitePhaseConfig,
    VoteRecord,
    JuryTrial,
    Tag,
    WormholeLink,
    ArticleAnalysis,
    TopicDailySnapshot,
    UserPostRegionLog,
)
from topics.forms import ArgumentForm
from topics.ai_utils import get_embedding, find_similar_topics, analyze_content
from .users import get_and_refresh_profile, get_base_context

# ✅ 設定每日 AI 診斷配額
AI_LIMIT_PER_DAY = 10

def get_request_country_code(request):
    """Return a privacy-safe two-letter country code; never inspect or store an IP."""
    country = request.headers.get('CF-IPCountry') or request.META.get('HTTP_CF_IPCOUNTRY')
    if country:
        country = country.strip().upper()
        if re.fullmatch(r'[A-Z]{2}', country) and country not in ('XX', 'T1'):
            return country

    test_country = request.headers.get('X-Test-Country') or request.META.get('HTTP_X_TEST_COUNTRY')
    if test_country:
        test_country = test_country.strip().upper()
        if re.fullmatch(r'[A-Z]{2}', test_country):
            return test_country

    return os.environ.get('VERITAS_DEFAULT_COUNTRY', 'UNKNOWN').strip().upper()[:2] or 'UNKNOWN'

def record_post_region(request, profile):
    UserPostRegionLog.objects.create(
        user=profile,
        country_code=get_request_country_code(request),
    )

def record_topic_daily_snapshot(topic):
    support_relations = list(
        Relation.objects.filter(
            target=topic,
            relation_type='SUPPORT',
            status='ACTIVE',
        ).values_list('source__upvotes', flat=True)
    )
    oppose_relations = list(
        Relation.objects.filter(
            target=topic,
            relation_type='OPPOSE',
            status='ACTIVE',
        ).values_list('source__upvotes', flat=True)
    )
    has_support_relations = Relation.objects.filter(target=topic, relation_type='SUPPORT').exists()
    has_oppose_relations = Relation.objects.filter(target=topic, relation_type='OPPOSE').exists()
    support_votes = sum(support_relations) if has_support_relations else topic.upvotes
    oppose_votes = sum(oppose_relations) if has_oppose_relations else topic.downvotes
    snapshot, _ = TopicDailySnapshot.objects.update_or_create(
        topic=topic,
        date=timezone.now().date(),
        defaults={
            'support_votes': support_votes,
            'oppose_votes': oppose_votes,
            'net_support': support_votes - oppose_votes,
        },
    )
    return snapshot

def index(request):
    current_lang = request.LANGUAGE_CODE
    
    base_topics = Topic.objects.filter(language=current_lang, status__in=['ACTIVE', 'FROZEN']).annotate(
        total_support=Coalesce(Sum('incoming_links__source__upvotes', filter=Q(incoming_links__relation_type='SUPPORT', incoming_links__status='ACTIVE')), 0),
        total_oppose=Coalesce(Sum('incoming_links__source__upvotes', filter=Q(incoming_links__relation_type='OPPOSE', incoming_links__status='ACTIVE')), 0),
        heat_score=F('total_support') + F('total_oppose')
    ).order_by('-heat_score', '-created_at')

    hot_paginator = Paginator(base_topics, 10) 
    hot_page_number = request.GET.get('hot_page', 1)
    hot_topics_page = hot_paginator.get_page(hot_page_number)

    hot_topics = []
    for topic in hot_topics_page:
        topic.total_votes = topic.total_support + topic.total_oppose
        topic.support_percentage = (
            round(topic.total_support * 100 / topic.total_votes)
            if topic.total_votes else 0
        )
        topic.oppose_percentage = (
            100 - topic.support_percentage if topic.total_votes else 0
        )
        topic.top_support = topic.incoming_links.filter(relation_type='SUPPORT', status='ACTIVE').order_by('-source__upvotes').first()
        if topic.top_support: topic.top_support = topic.top_support.source
        topic.top_oppose = topic.incoming_links.filter(relation_type='OPPOSE', status='ACTIVE').order_by('-source__upvotes').first()
        if topic.top_oppose: topic.top_oppose = topic.top_oppose.source
        hot_topics.append(topic)

    new_topics_raw = Topic.objects.filter(language=current_lang).order_by('-created_at')
    new_paginator = Paginator(new_topics_raw, 15)
    new_page_number = request.GET.get('new_page', 1)
    new_topics_page = new_paginator.get_page(new_page_number)

    from topics.models import UserProfile
    top_users = UserProfile.objects.all().order_by('-reputation')[:10]
    active_tab = request.GET.get('tab', 'hot')
    
    popular_tags = Tag.objects.filter(language=current_lang).annotate(
        num_topics=Count('topics', filter=Q(topics__status__in=['ACTIVE', 'FROZEN']))
    ).filter(num_topics__gt=0).order_by('-num_topics')[:12]

    context = get_base_context(request)
    context.update({
        'hot_topics': hot_topics,
        'hot_topics_page': hot_topics_page, 
        'new_topics_page': new_topics_page,
        'top_users': top_users,
        'active_tab': active_tab,
        'popular_tags': popular_tags,
        'slogan': "Make the World Make Sense Again"
    })
    return render(request, 'topics/index.html', context)

def search(request):
    query = request.GET.get('q')
    current_lang = request.LANGUAGE_CODE
    results = Topic.objects.filter(
        language=current_lang,
        title__icontains=query,
        status='ACTIVE',
    ).annotate(
        reply_count=Count('incoming_links', filter=Q(incoming_links__status='ACTIVE')),
    ).order_by('-reply_count') if query else []
    context = get_base_context(request)
    context.update({'query': query, 'results': results, 'count': len(results)})
    return render(request, 'topics/search_result.html', context)

def tag_feed(request, tag_name):
    current_lang = request.LANGUAGE_CODE
    tag = get_object_or_404(Tag, name=tag_name, language=current_lang)
    sort_by = request.GET.get('sort', 'heat')
    
    base_topics = Topic.objects.filter(tags=tag, status__in=['ACTIVE', 'FROZEN'])
    
    if sort_by == 'date':
        base_topics = base_topics.order_by('-created_at')
    else:
        base_topics = base_topics.annotate(
            args_support=Coalesce(Sum('incoming_links__source__upvotes', filter=Q(incoming_links__relation_type='SUPPORT', incoming_links__status='ACTIVE')), 0),
            args_oppose=Coalesce(Sum('incoming_links__source__upvotes', filter=Q(incoming_links__relation_type='OPPOSE', incoming_links__status='ACTIVE')), 0),
            heat_score=F('args_support') + F('args_oppose')
        ).order_by('-heat_score', '-created_at')

    paginator = Paginator(base_topics, 15)
    page_number = request.GET.get('page', 1)
    topics_page = paginator.get_page(page_number)

    context = get_base_context(request)
    context.update({
        'tag': tag,
        'topics_page': topics_page,
        'sort_by': sort_by
    })
    return render(request, 'topics/tag_feed.html', context)

def topic_detail(request, topic_id):
    topic = get_object_or_404(Topic, pk=topic_id)
    ai_context = {}
    current_lang = request.LANGUAGE_CODE

    if request.method == 'POST':
        if not request.user.is_authenticated: return redirect('login')
        if topic.status == 'ARGUMENT':
            messages.error(request, _("⚠️ 此觀點目前僅作為論據存在。請先花費 3 AP 點擊「升級為獨立議題」展開討論！"))
            return redirect('topic_detail', topic_id=topic.id)
            
        form = ArgumentForm(request.POST)
        if form.is_valid():
            profile = get_and_refresh_profile(request.user)
            stance = form.cleaned_data['stance']
            content = form.cleaned_data['content']
            source_url = form.cleaned_data['source_url'] or ''
            evidence_level = int(form.cleaned_data.get('evidence_level', 0))
            
            if not source_url.strip(): evidence_level = 0
            
            force_submit = request.POST.get('force_submit') == 'true'
            cost = 5 if stance == 'EXTENSION' else 2
            
            if profile.daily_ap < cost:
                messages.error(request, _("⚠️ 精力值不足！發表此觀點需要 {} AP。").format(cost))
                return redirect('topic_detail', topic_id=topic.id)

            # ✅ AI 診斷配額檢查
            if not force_submit:
                user_api_key = request.headers.get('X-User-OpenRouter-Key')
                if not user_api_key and profile.daily_ai_count >= AI_LIMIT_PER_DAY:
                    messages.error(request, _("❌ 您今日的 AI 智能診斷配額已用完 ({}/{} )。請明日再來。").format(AI_LIMIT_PER_DAY, AI_LIMIT_PER_DAY))
                    return redirect('topic_detail', topic_id=topic.id)

                embedding = get_embedding(content)
                similar_topics = find_similar_topics(embedding, language=current_lang) 
                analysis = analyze_content(
                    content,
                    language=current_lang,
                    user_api_key=user_api_key,
                    model=request.headers.get('X-User-OpenRouter-Model'),
                )
                
                # ✅ 計數增加
                if not user_api_key:
                    profile.daily_ai_count += 1
                    profile.save()

                needs_warning = False
                if similar_topics: needs_warning = True
                if not analysis.get('is_valid_statement') or not analysis.get('is_independent', True) or \
                   analysis.get('has_emotion') or analysis.get('has_fallacy') or analysis.get('is_injection'): 
                    needs_warning = True
                
                if needs_warning:
                    ai_context = {
                        'ai_warning_active': True,
                        'similar_topics': similar_topics, 'analysis': analysis,
                        'temp_embedding': json.dumps(embedding) if embedding else "",
                        'ai_tags_json': json.dumps(analysis.get('tags', [])),
                        'submitted_stance': stance, 'submitted_content': content,
                        'submitted_source': source_url, 'submitted_evidence_level': evidence_level, 
                        'ai_warning_tag': analysis.get('fallacy_type', _('疑似違規')) if analysis and analysis.get('fallacy_type') else _('疑似重複')
                    }
            
            if not ai_context:
                profile.daily_ap -= cost
                profile.save()
                
                if force_submit:
                    temp_embedding = request.POST.get('temp_embedding', '')
                    ai_warning_tag = request.POST.get('ai_warning_tag', '')
                    evidence_level = int(request.POST.get('evidence_level', 0))
                    source_url = request.POST.get('source_url', '')
                    if not source_url.strip(): evidence_level = 0
                    try: tags_list = json.loads(request.POST.get('ai_tags_json', '[]'))
                    except: tags_list = []
                else:
                    temp_embedding = json.dumps(embedding) if embedding else ""
                    ai_warning_tag = ""
                    tags_list = analysis.get('tags', []) if 'analysis' in locals() else []

                new_argument = Topic.objects.create(
                    title=content, author=profile, source_url=source_url,
                    evidence_level=evidence_level, language=current_lang, 
                    status='ACTIVE' if stance == 'EXTENSION' else 'ARGUMENT', upvotes=1,
                    embedding_json=temp_embedding, ai_warning=ai_warning_tag if force_submit else ""
                ) 
                
                if stance == 'EXTENSION':
                    for t_name in tags_list:
                        t_name = t_name.strip().strip('#')
                        if t_name:
                            tag_obj, _created = Tag.objects.get_or_create(name=t_name, language=current_lang)
                            new_argument.tags.add(tag_obj)
                            
                VoteRecord.objects.create(user=profile, topic=new_argument)
                Relation.objects.create(
                    source=new_argument,
                    target=topic,
                    relation_type=stance,
                    created_by=profile,
                )
                record_post_region(request, profile)
                record_topic_daily_snapshot(topic)
                
                if topic.author.user != request.user:
                    from topics.models import Notification
                    title_snippet = topic.title[:30] + ("..." if len(topic.title) > 30 else "")
                    stance_str = _("支持") if stance == 'SUPPORT' else _("反對") if stance == 'OPPOSE' else _("延伸")
                    Notification.objects.create(
                        user=topic.author,
                        category='SOCIAL',
                        message=_('💬 %(display_id)s 對您的議題「%(title)s」發表了%(stance)s。') % {
                            'display_id': profile.display_id,
                            'title': title_snippet,
                            'stance': stance_str,
                        }
                    )

                if force_submit: messages.warning(request, _("⚠️ 觀點已強制發布，並標記了 AI 存疑標籤。"))
                else: messages.success(request, _("發布成功！已扣除 {} AP。").format(cost))
                return redirect('topic_detail', topic_id=topic.id)
    else: form = ArgumentForm()

    incoming_relations = topic.incoming_links.exclude(status='SEVERED')
    outgoing_extensions = topic.outgoing_links.exclude(status='SEVERED').filter(relation_type='EXTENSION')
    parent_relations = topic.outgoing_links.exclude(status='SEVERED').exclude(relation_type='EXTENSION')

    supports = list(incoming_relations.filter(relation_type='SUPPORT').order_by('-source__upvotes'))
    opposes = list(incoming_relations.filter(relation_type='OPPOSE').order_by('-source__upvotes'))
    discussion_ids = {
        rel.source_id
        for rel in supports + opposes
        if rel.source.status in ('ACTIVE', 'FROZEN', 'DISPROVEN')
    }
    discussion_totals = {
        topic_id: {'SUPPORT': 0, 'OPPOSE': 0}
        for topic_id in discussion_ids
    }
    if discussion_ids:
        for row in (
            Relation.objects
            .filter(
                target_id__in=discussion_ids,
                relation_type__in=('SUPPORT', 'OPPOSE'),
                status='ACTIVE',
            )
            .values('target_id', 'relation_type')
            .annotate(total=Sum('source__upvotes'))
        ):
            discussion_totals[row['target_id']][row['relation_type']] = row['total'] or 0
    for rel in supports + opposes:
        totals = discussion_totals.get(rel.source_id)
        if totals:
            rel.source.total_support_score = totals['SUPPORT']
            rel.source.total_oppose_score = totals['OPPOSE']
    support_votes = sum(
        relation.source.upvotes for relation in supports if relation.status == 'ACTIVE'
    )
    oppose_votes = sum(
        relation.source.upvotes for relation in opposes if relation.status == 'ACTIVE'
    )
    total_votes = support_votes + oppose_votes
    support_percentage = round(support_votes * 100 / total_votes) if total_votes else 0
    oppose_percentage = 100 - support_percentage if total_votes else 0
    total_motions = sum((
        topic.motion_fallacy,
        topic.motion_ambiguous,
        topic.motion_inflammatory,
        topic.motion_duplicate,
        topic.motion_false_evidence,
    ))

    wormhole_data = None
    wormhole = WormholeLink.objects.filter(Q(topic_a=topic) | Q(topic_b=topic)).first()
    if wormhole:
        resonant_topic = wormhole.topic_b if wormhole.topic_a == topic else wormhole.topic_a
        res_supports = Relation.objects.filter(
            target=resonant_topic,
            relation_type='SUPPORT',
            status='ACTIVE',
        ).order_by('-source__upvotes')
        res_opposes = Relation.objects.filter(
            target=resonant_topic,
            relation_type='OPPOSE',
            status='ACTIVE',
        ).order_by('-source__upvotes')
        lang_display = _('英語') if resonant_topic.language == 'en' else _('繁體中文')
        support_count = sum(rel.source.upvotes for rel in res_supports)
        oppose_count = sum(rel.source.upvotes for rel in res_opposes)
        resonant_total_votes = support_count + oppose_count
        resonant_support_percentage = (
            round(support_count * 100 / resonant_total_votes) if resonant_total_votes else 0
        )
        wormhole_data = {
            'similarity': wormhole.similarity_score,
            'topic': resonant_topic,
            'lang_display': lang_display,
            'support_count': support_count,
            'oppose_count': oppose_count,
            'total_votes': resonant_total_votes,
            'support_percentage': resonant_support_percentage,
            'oppose_percentage': (
                100 - resonant_support_percentage if resonant_total_votes else 0
            ),
            'top_support': res_supports.first().source if res_supports.exists() else None,
            'top_oppose': res_opposes.first().source if res_opposes.exists() else None,
        }

    try: topic_is_immune = (topic.jurytrial.verdict == 'INNOCENT')
    except: topic_is_immune = False

    graph_nodes = []
    graph_edges = []
    added_node_ids = set()
    added_edges = set() 
    queue = [(topic, 0, 'main')]
    MAX_DEPTH = 2 
    
    while queue:
        curr_t, depth, n_type = queue.pop(0)
        if curr_t.id not in added_node_ids:
            is_root = (curr_t.id == topic.id)
            color_bg = '#95a5a6'; color_border = '#7f8c8d'; font_color = '#ffffff'
            if is_root:
                color_bg = '#00529B'; color_border = '#003d73'
            elif n_type == 'support':
                color_bg = '#2ecc71'; color_border = '#27ae60'
            elif n_type == 'oppose':
                color_bg = '#e74c3c'; color_border = '#c0392b'
            elif n_type == 'wormhole':
                color_bg = '#9b59b6'; color_border = '#8e44ad'
            
            node_dict = {
                'id': curr_t.id,
                'title': f"{curr_t.title}\n(👍 {curr_t.upvotes})",
                'color': {'background': color_bg, 'border': color_border},
                'font': {'color': font_color},
                'shape': 'box' if is_root else 'dot',
                'size': min(max(12, curr_t.upvotes * 1.5 + 8), 45) if not is_root else None,
                'label': (curr_t.title[:20] + "...") if is_root else None
            }
            graph_nodes.append(node_dict)
            added_node_ids.add(curr_t.id)

        if depth < MAX_DEPTH:
            for rel in curr_t.incoming_links.filter(status='ACTIVE').select_related('source'):
                edge_id = (rel.source.id, curr_t.id, rel.relation_type)
                if edge_id not in added_edges:
                    added_edges.add(edge_id)
                    graph_edges.append({'from': rel.source.id, 'to': curr_t.id, 'arrows': 'to', 'color': '#2ecc71' if rel.relation_type == 'SUPPORT' else '#e74c3c'})
                    queue.append((rel.source, depth + 1, rel.relation_type.lower()))

    context = get_base_context(request)
    context.update({
        'topic': topic, 'supports': supports, 'opposes': opposes,
        'stats': {
            'support_votes': support_votes,
            'oppose_votes': oppose_votes,
            'total_votes': total_votes,
            'total_motions': total_motions,
            'support_percentage': support_percentage,
            'oppose_percentage': oppose_percentage,
        },
        'topic_is_immune': topic_is_immune, 
        'form': form,
        'graph_nodes_json': json.dumps(graph_nodes), 'graph_edges_json': json.dumps(graph_edges),
        'wormhole_data': wormhole_data, 
        'topic_i18n': {
            'share_image_failed': _('生成分享圖失敗，請稍後再試。'),
            'generating': _('⏳ 生成中...'),
            'vote_confirm': _('本次點讚將消耗 1 AP（當前剩餘 {ap} AP），點讚後不可撤銷；若該議題/論點最終被陪審團判為證偽，您將承擔 -1 信誉分懲罰。確定要支持嗎？'),
            'voted': _('已點讚'),
        },
    })
    if request.user.is_authenticated:
        profile = get_and_refresh_profile(request.user)
        context['profile'] = profile
        context['daily_ap'] = profile.daily_ap
        context['voted_topic_ids'] = set(
            VoteRecord.objects.filter(user=profile).values_list('topic_id', flat=True)
        )
        context['remaining_ai_quota'] = max(0, AI_LIMIT_PER_DAY - profile.daily_ai_count)
    else:
        context['remaining_ai_quota'] = AI_LIMIT_PER_DAY
    if ai_context: context.update(ai_context)
    return render(request, 'topics/detail.html', context)

@login_required
def create_topic(request):
    profile = get_and_refresh_profile(request.user)
    context = get_base_context(request)
    context.update({
        'profile': profile,
        'remaining_ai_quota': max(0, AI_LIMIT_PER_DAY - profile.daily_ai_count),
    })
    current_lang = request.LANGUAGE_CODE
    source_analysis = None
    analysis_id = request.GET.get('analysis_id') or request.POST.get('analysis_id')
    node_id = request.GET.get('node_id') or request.POST.get('node_id')
    source_node = None

    if analysis_id:
        source_analysis = ArticleAnalysis.objects.filter(id=analysis_id).first()
        if source_analysis:
            context['analysis_id'] = str(source_analysis.id)
            context['from_analysis'] = source_analysis
            if node_id:
                source_node = get_object_or_404(
                    ArgumentNode,
                    analysis=source_analysis,
                    node_id=node_id,
                )
                context['node_id'] = source_node.node_id
                context['from_analysis_node'] = source_node
                if not request.POST:
                    context['title'] = source_node.node_text
            else:
                context['lock_topic_title'] = True
                context['analysis_title_hint'] = source_analysis.original_title
                context['analysis_source_summary'] = source_analysis.root_summary or source_analysis.original_text[:200]
                if not request.POST:
                    context['title'] = source_analysis.original_title
                    context['source_url'] = source_analysis.source_url or ''
    
    if request.method == 'GET': 
        return render(request, 'topics/create_topic.html', context)
        
    if request.method == 'POST':
        if profile.daily_ap < 5:
            messages.error(request, _("精力值不足！發起新議題需要 5 AP。"))
            return redirect('index')
            
        title = request.POST.get('title')
        support_reason = request.POST.get('support_reason')
        source_url = request.POST.get('source_url', '')
        evidence_level = int(request.POST.get('evidence_level', 0)) 
        force_submit = request.POST.get('force_submit') == 'true'
        if not title and source_analysis:
            title = source_analysis.original_title
        
        if not source_url.strip(): evidence_level = 0
        if not title:
            messages.error(request, _("請填寫議題內容。"))
            return render(request, 'topics/create_topic.html', context)

        # ✅ AI 診斷配額檢查
        if not force_submit:
            user_api_key = request.headers.get('X-User-OpenRouter-Key')
            if not user_api_key and profile.daily_ai_count >= AI_LIMIT_PER_DAY:
                messages.error(request, _("❌ 您今日的 AI 智能診斷配額已用完 ({}/{} )。請明日再來。").format(AI_LIMIT_PER_DAY, AI_LIMIT_PER_DAY))
                return render(request, 'topics/create_topic.html', context)

            embedding = get_embedding(title)
            similar_topics = find_similar_topics(embedding, language=current_lang)
            analysis = analyze_content(
                title,
                language=current_lang,
                user_api_key=user_api_key,
                model=request.headers.get('X-User-OpenRouter-Model'),
            )
            
            # ✅ 計數增加
            if not user_api_key:
                profile.daily_ai_count += 1
                profile.save()
                context['remaining_ai_quota'] = max(0, AI_LIMIT_PER_DAY - profile.daily_ai_count)

            needs_warning = False
            if similar_topics: needs_warning = True
            if not analysis.get('is_valid_statement') or not analysis.get('is_independent', True) or \
               analysis.get('has_emotion') or analysis.get('has_fallacy') or analysis.get('is_injection'): 
                needs_warning = True
            
            if needs_warning:
                context.update({
                    'title': title, 'support_reason': support_reason, 'evidence_level': evidence_level,
                    'source_url': source_url, 'similar_topics': similar_topics, 'analysis': analysis,
                    'analysis_id': str(source_analysis.id) if source_analysis else '',
                    'node_id': source_node.node_id if source_node else '',
                    'temp_embedding': json.dumps(embedding) if embedding else "",
                    'ai_tags_json': json.dumps(analysis.get('tags', [])),
                    'ai_warning_tag': analysis.get('fallacy_type', _('疑似違規')) if analysis and analysis.get('fallacy_type') else _('疑似重複')
                })
                return render(request, 'topics/create_topic.html', context)

        profile.daily_ap -= 5
        profile.save()
        
        if force_submit:
            temp_embedding = request.POST.get('temp_embedding', '')
            ai_warning_tag = request.POST.get('ai_warning_tag', '')
            evidence_level = int(request.POST.get('evidence_level', 0))
            source_url = request.POST.get('source_url', '')
            if not source_url.strip(): evidence_level = 0
            try: tags_list = json.loads(request.POST.get('ai_tags_json', '[]'))
            except: tags_list = []
        else:
            temp_embedding = json.dumps(embedding) if embedding else ""
            ai_warning_tag = ""
            tags_list = analysis.get('tags', [])
            
        new_topic = Topic.objects.create(
            title=title, author=profile, source_url=source_url, evidence_level=evidence_level,
            language=current_lang, status='ACTIVE', upvotes=1, 
            embedding_json=temp_embedding, ai_warning=ai_warning_tag if force_submit else ""
        )
        record_post_region(request, profile)
        record_topic_daily_snapshot(new_topic)

        if source_analysis and source_node:
            source_node.matched_topic = new_topic
            source_node.match_similarity = 100.0
            source_node.save(update_fields=['matched_topic', 'match_similarity'])
        elif source_analysis:
            source_analysis.topic = new_topic
            source_analysis.save(update_fields=['topic'])
        
        for t_name in tags_list:
            t_name = t_name.strip().strip('#')
            if t_name:
                tag_obj, _created = Tag.objects.get_or_create(name=t_name, language=current_lang)
                new_topic.tags.add(tag_obj)
                
        VoteRecord.objects.create(user=profile, topic=new_topic)

        if support_reason and support_reason.strip():
            new_argument = Topic.objects.create(
                title=support_reason.strip(), author=profile, status='ARGUMENT', upvotes=1, language=current_lang 
            )
            VoteRecord.objects.create(user=profile, topic=new_argument)
            Relation.objects.create(
                source=new_argument,
                target=new_topic,
                relation_type='SUPPORT',
                created_by=profile,
            )
            record_topic_daily_snapshot(new_topic)

        if force_submit: messages.warning(request, _("⚠️ 議題已強制發布，並標記了 AI 存疑標籤。"))
        else: messages.success(request, _("🎉 議題發布成功！已扣除 5 AP。"))
        return redirect('topic_detail', topic_id=new_topic.id)

@login_required
def vote(request, topic_id, vote_type):
    referer = request.META.get('HTTP_REFERER', '/')
    profile = get_and_refresh_profile(request.user)

    try:
        with transaction.atomic():
            topic = Topic.objects.select_for_update().get(pk=topic_id)
            locked_profile = type(profile).objects.select_for_update().get(pk=profile.pk)

            if topic.author_id == locked_profile.pk:
                messages.warning(request, _("您不能給自己的觀點投票。"))
                return HttpResponseRedirect(referer)
            if VoteRecord.objects.filter(user=locked_profile, topic=topic).exists():
                messages.warning(request, _("您已經支持過這個觀點了。"))
                return HttpResponseRedirect(referer)
            if locked_profile.daily_ap < 1:
                messages.error(request, _("精力值不足！投票需要 1 AP。"))
                return HttpResponseRedirect(referer)
            if vote_type != 'up':
                return HttpResponseRedirect(referer)

            topic.upvotes += 1
            topic.save(update_fields=['upvotes'])
            if topic.author_id != locked_profile.pk:
                topic.author.reputation = topic.author.reputation + 0.1
                topic.author.save(update_fields=['reputation'])
            locked_profile.daily_ap -= 1
            locked_profile.save(update_fields=['daily_ap'])
            try:
                VoteRecord.objects.create(user=locked_profile, topic=topic)
            except IntegrityError:
                transaction.set_rollback(True)
                messages.warning(request, _("您已經支持過這個觀點了。"))
                return HttpResponseRedirect(referer)

            record_topic_daily_snapshot(topic)

            if topic.author_id != locked_profile.pk:
                from topics.models import Notification
                title_snippet = topic.title[:30] + ("..." if len(topic.title) > 30 else "")
                Notification.objects.create(
                    user=topic.author,
                    category='SOCIAL',
                    message=_('👍 您的觀點「%(title)s」獲得了 %(display_id)s 的點讚支持！') % {
                        'title': title_snippet,
                        'display_id': locked_profile.display_id,
                    }
                )
            messages.success(request, _("投票成功！"))
    except IntegrityError:
        messages.warning(request, _("您已經支持過這個觀點了。"))
    return HttpResponseRedirect(request.META.get('HTTP_REFERER', '/'))

@login_required
def activate_topic(request, topic_id):
    topic = get_object_or_404(Topic, pk=topic_id)
    profile = get_and_refresh_profile(request.user)
    current_lang = request.LANGUAGE_CODE 
    if topic.status != 'ARGUMENT': return redirect('topic_detail', topic_id=topic.id)
    
    context = get_base_context(request)
    context['topic'] = topic
    
    if request.method == 'GET': 
        return render(request, 'topics/activate.html', context)
        
    if request.method == 'POST':
        if profile.daily_ap < 3:
            messages.error(request, _("精力值不足！需要 3 AP。"))
            return redirect('topic_detail', topic_id=topic.id)
            
        content = request.POST.get('content')
        source_url = request.POST.get('source_url', '')
        evidence_level = int(request.POST.get('evidence_level', 0))
        if not source_url.strip(): evidence_level = 0
            
        if not content:
            messages.error(request, _("請填寫開題理由。"))
            return render(request, 'topics/activate.html', context)
            
        try:
            analysis = analyze_content(
                topic.title,
                language=current_lang,
                user_api_key=request.headers.get('X-User-OpenRouter-Key'),
                model=request.headers.get('X-User-OpenRouter-Model'),
            )
            tags_list = analysis.get('tags', [])
            for t_name in tags_list:
                t_name = t_name.strip().strip('#')
                if t_name:
                    tag_obj, _created = Tag.objects.get_or_create(name=t_name, language=current_lang)
                    topic.tags.add(tag_obj)
        except: pass
            
        profile.daily_ap -= 3
        profile.save()
        topic.status = 'ACTIVE'
        topic.upvotes += 1
        topic.save()
        VoteRecord.objects.create(user=profile, topic=topic)
        
        new_argument = Topic.objects.create(
            title=content, author=profile, status='ARGUMENT', upvotes=1,
            source_url=source_url, evidence_level=evidence_level, language=current_lang 
        )
        VoteRecord.objects.create(user=profile, topic=new_argument)
        Relation.objects.create(
            source=new_argument,
            target=topic,
            relation_type=request.POST.get('stance'),
            created_by=profile,
        )
        messages.success(request, _("🚀 激活成功！已升級為獨立主議題。"))
        return redirect('topic_detail', topic_id=topic.id)

def legal_docs(request):
    context = get_base_context(request)
    return render(request, 'topics/legal.html', context)