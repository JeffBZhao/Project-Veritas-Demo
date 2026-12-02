import os
import json
import django
from pathlib import Path

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.auth.models import User
from django.utils import timezone
from topics.models import UserProfile, ArticleAnalysis, ArgumentNode, Topic, VoteRecord

user, _ = User.objects.get_or_create(username='logicbuilder_001')
profile, _ = UserProfile.objects.get_or_create(
    user=user,
    defaults={'display_id': 'logicbuilder_001', 'verification_status': 'DEMO_VERIFIED', 'reputation': 50.0, 'daily_ap': 10},
)
profile.display_id = 'logicbuilder_001'
profile.verification_status = 'DEMO_VERIFIED'
profile.save()

text = Path('logicbuilder_demo_article.txt').read_text(encoding='utf-8')

dag = {
    "title": "甘迺迪中心關閉事件之邏輯解剖",
    "nodes": [
        {
            "id": "N1",
            "node_text": "甘迺迪中心董事會因財務問題與命名爭議投票決定立即關閉。",
            "parent_id": None,
            "relation_type": "NONE",
        },
        {
            "id": "N2",
            "node_text": "甘迺迪中心面臨嚴重的設施損壞，急需翻修資金。",
            "parent_id": "N1",
            "relation_type": "AND",
            "level": 1,
            "group_id": "root-and",
        },
        {
            "id": "N3",
            "node_text": "董事會表示，命名爭議使翻修資金難以到位。",
            "parent_id": "N1",
            "relation_type": "AND",
            "level": 1,
            "group_id": "root-and",
        },
        {
            "id": "N4",
            "node_text": "董事會指出，川普不會在未獲命名認可時提供翻修資金。",
            "parent_id": "N1",
            "relation_type": "OR",
            "level": 1,
            "group_id": "root-or",
        },
        {
            "id": "N5",
            "node_text": "法院裁定未經國會批准，不得在甘迺迪中心添加川普的名字。",
            "parent_id": "N1",
            "relation_type": "OR",
            "level": 1,
            "group_id": "root-or",
        },
        {
            "id": "N6",
            "node_text": "甘迺迪中心的法定紀念用途限制名稱變更，須經國會授權。",
            "parent_id": "N2",
            "relation_type": "AND",
            "level": 2,
            "group_id": "facilities-and",
        },
        {
            "id": "N7",
            "node_text": "設施檢查指出，主要場館系統已需立即翻修。",
            "parent_id": "N6",
            "relation_type": "AND",
            "level": 3,
            "group_id": "inspection-and",
        },
    ],
}

analysis = ArticleAnalysis.objects.create(
    user=user,
    topic=None,
    original_title='甘迺迪中心關閉事件之邏輯解剖',
    original_text=text,
    source_url='https://example.com/kennedy-center',
    dag_json=dag,
    root_summary='甘迺迪中心董事會因財務問題與命名爭議投票決定立即關閉。',
    conclusion_status='UNKNOWN',
    status='COMPLETED',
    is_public=True,
    language='zh-hant',
    view_count=1,
    created_at=timezone.now(),
)

supporter_user, _ = User.objects.get_or_create(username='logicbuilder_supporter')
supporter_profile, _ = UserProfile.objects.get_or_create(
    user=supporter_user,
    defaults={
        'display_id': 'logicbuilder_supporter',
        'verification_status': 'DEMO_VERIFIED',
        'reputation': 50.0,
        'daily_ap': 10,
    },
)
supported_topic = Topic.objects.create(
    title=dag['nodes'][2]['node_text'],
    author=profile,
    language='zh-hant',
    status='ACTIVE',
    upvotes=2,
)
VoteRecord.objects.get_or_create(user=profile, topic=supported_topic)
VoteRecord.objects.get_or_create(user=supporter_profile, topic=supported_topic)

disproven_topic = Topic.objects.create(
    title=dag['nodes'][6]['node_text'],
    author=profile,
    language='zh-hant',
    status='DISPROVEN',
    upvotes=1,
    downvotes=4,
)
VoteRecord.objects.get_or_create(user=profile, topic=disproven_topic)
matched_topics = {
    'N3': supported_topic,
    'N7': disproven_topic,
}

created_nodes = {}
for order, node in enumerate(dag['nodes']):
    parent_obj = None
    if node.get('parent_id'):
        parent_obj = created_nodes.get(str(node.get('parent_id')))
    arg = ArgumentNode.objects.create(
        analysis=analysis,
        node_id=str(node.get('id')),
        parent=parent_obj,
        node_text=str(node.get('node_text'))[:5000],
        node_type='CONCLUSION' if node.get('parent_id') is None else 'PREMISE',
        relation_type=str(node.get('relation_type') or 'NONE').upper(),
        node_status='UNKNOWN',
        matched_topic=matched_topics.get(str(node.get('id'))),
        match_similarity=100.0 if str(node.get('id')) in matched_topics else 0.0,
        order=order,
    )
    created_nodes[str(arg.node_id)] = arg

english_title = 'Should Libraries Remain Open as Cooling Centers During Heat Alerts?'
english_text = (
    'The city should keep public libraries open as cooling centers during extreme-heat alerts. '
    'Some residents have limited access to private transport, and several branches are within '
    'walking distance of those neighborhoods. Critics argue that library branches cannot safely '
    'serve as cooling centers because one location lacks a step-free entrance. The city has not '
    'published a staffing plan for extended hours, although a draft estimates that existing staff '
    'could cover the additional operating time.'
)
english_dag = {
    'title': english_title,
    'nodes': [
        {
            'id': 'N1',
            'node_text': 'The city should keep public libraries open as cooling centers during extreme-heat alerts.',
            'parent_id': None,
            'relation_type': 'NONE',
            'level': 0,
        },
        {
            'id': 'N2',
            'node_text': 'Library branches cannot safely serve as cooling centers during heat alerts.',
            'parent_id': 'N1',
            'relation_type': 'AND',
            'level': 1,
            'group_id': 'root-and',
        },
        {
            'id': 'N3',
            'node_text': 'Several branches are within walking distance of neighborhoods with limited access to private transport.',
            'parent_id': 'N1',
            'relation_type': 'AND',
            'level': 1,
            'group_id': 'root-and',
        },
        {
            'id': 'N4',
            'node_text': 'One branch lacks a step-free entrance, limiting access for some residents.',
            'parent_id': 'N2',
            'relation_type': 'OR',
            'level': 2,
            'group_id': 'safety-or',
        },
        {
            'id': 'N5',
            'node_text': 'The city has not published a staffing plan for operating branches during heat alerts.',
            'parent_id': 'N2',
            'relation_type': 'OR',
            'level': 2,
            'group_id': 'safety-or',
        },
        {
            'id': 'N6',
            'node_text': 'A draft staffing plan estimates that existing staff could cover the extended hours.',
            'parent_id': 'N5',
            'relation_type': 'AND',
            'level': 3,
            'group_id': 'staffing-and',
        },
    ],
}
english_analysis, _ = ArticleAnalysis.objects.update_or_create(
    user=user,
    original_title=english_title,
    language='en',
    defaults={
        'topic': None,
        'original_text': english_text,
        'source_url': 'https://example.com/library-cooling-centres',
        'dag_json': english_dag,
        'root_summary': english_dag['nodes'][0]['node_text'],
        'conclusion_status': 'UNKNOWN',
        'status': 'COMPLETED',
        'is_public': True,
        'view_count': 1,
        'created_at': timezone.now(),
    },
)

english_supported_topic, _ = Topic.objects.get_or_create(
    title=english_dag['nodes'][2]['node_text'],
    author=profile,
    language='en',
    defaults={'status': 'ACTIVE', 'upvotes': 2},
)
english_supported_topic.status = 'ACTIVE'
english_supported_topic.save(update_fields=['status'])
VoteRecord.objects.get_or_create(user=profile, topic=english_supported_topic)
VoteRecord.objects.get_or_create(user=supporter_profile, topic=english_supported_topic)

english_disproven_topic, _ = Topic.objects.get_or_create(
    title=english_dag['nodes'][1]['node_text'],
    author=profile,
    language='en',
    defaults={'status': 'DISPROVEN', 'upvotes': 1, 'downvotes': 4},
)
english_disproven_topic.status = 'DISPROVEN'
english_disproven_topic.save(update_fields=['status'])

english_discussion_topic, _ = Topic.objects.get_or_create(
    title=english_dag['nodes'][4]['node_text'],
    author=profile,
    language='en',
    defaults={'status': 'ACTIVE'},
)
english_discussion_topic.status = 'ACTIVE'
english_discussion_topic.save(update_fields=['status'])
english_matched_topics = {
    'N2': english_disproven_topic,
    'N3': english_supported_topic,
    'N5': english_discussion_topic,
}

for order, node in enumerate(english_dag['nodes']):
    parent_obj = None
    if node.get('parent_id'):
        parent_obj = ArgumentNode.objects.get(
            analysis=english_analysis,
            node_id=str(node['parent_id']),
        )
    ArgumentNode.objects.update_or_create(
        analysis=english_analysis,
        node_id=str(node['id']),
        defaults={
            'parent': parent_obj,
            'node_text': node['node_text'][:5000],
            'node_type': 'CONCLUSION' if parent_obj is None else 'PREMISE',
            'relation_type': str(node.get('relation_type') or 'NONE').upper(),
            'node_status': 'UNKNOWN',
            'matched_topic': english_matched_topics.get(str(node['id'])),
            'match_similarity': 100.0 if str(node['id']) in english_matched_topics else 0.0,
            'order': order,
        },
    )

print('chinese_analysis_id=', analysis.id)
print('english_analysis_id=', english_analysis.id)
print('english_is_public=', english_analysis.is_public)
print('english_node_count=', english_analysis.nodes.count())
