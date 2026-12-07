import importlib
import os
import re
import json

from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.conf import settings
from django.utils import translation
from django.urls import reverse
from django.db import IntegrityError, transaction

from topics.models import (
    ArgumentNode,
    Topic,
    UserProfile,
    Relation,
    VoteRecord,
    ArticleAnalysis,
    Tag,
    WormholeLink,
    UserPostRegionLog,
    TopicDailySnapshot,
)
from topics import ai_utils


def mark_analysis_successful(analysis):
    analysis.status = 'COMPLETED'
    analysis.dag_json = {
        'status': 'completed',
        'nodes': [{
            'id': 'root',
            'node_text': analysis.original_title or 'Test conclusion.',
            'parent_id': None,
        }],
    }
    analysis.model_used = 'openai/gpt-4o'
    analysis.save(update_fields=['status', 'dag_json', 'model_used'])


class UnverifiedUserUiTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ghost_user', password='demo123')
        self.profile = UserProfile.objects.create(
            user=self.user,
            display_id='Ghost_001',
            verification_status='UNVERIFIED',
            reputation=45.0,
            daily_ap=5,
        )
        self.topic = Topic.objects.create(
            title='Test topic for unverified label',
            author=self.profile,
            status='ACTIVE',
            language='zh-hant',
            upvotes=1,
        )

    def test_profile_page_shows_unverified_label(self):
        client = Client(HTTP_HOST='localhost')
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'zh-hant'
        client.force_login(self.user)
        response = client.get('/profile/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '未認證用戶')

    def test_topic_detail_page_shows_unverified_label(self):
        client = Client(HTTP_HOST='localhost')
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'zh-hant'
        response = client.get(f'/topic/{self.topic.id}/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '未認證用戶')

    def test_settings_page_has_demo_verify_form_outside_main_form(self):
        client = Client(HTTP_HOST='localhost')
        client.force_login(self.user)
        response = client.get('/settings/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8', 'ignore')
        first_form_close = html.find('</form>')
        verify_form_index = html.find('action="/settings/demo-verify/"')
        self.assertGreater(verify_form_index, first_form_close)

    def test_topic_page_links_unverified_badge_to_each_author_id(self):
        second_user = User.objects.create_user(username='ghost_user_2', password='demo123')
        second_profile = UserProfile.objects.create(
            user=second_user,
            display_id='Ghost_002',
            verification_status='UNVERIFIED',
            reputation=35.0,
            daily_ap=5,
        )
        support_topic = Topic.objects.create(
            title='Support topic from second ghost user',
            author=second_profile,
            status='ACTIVE',
            language='zh-hant',
            upvotes=1,
        )
        Relation.objects.create(
            source=support_topic,
            target=self.topic,
            relation_type='SUPPORT',
        )

        client = Client(HTTP_HOST='localhost')
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'zh-hant'
        response = client.get(f'/topic/{self.topic.id}/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Ghost_002')
        self.assertContains(response, '未認證用戶')
        self.assertContains(response, 'Ghost_002</a>')

    def test_ai_utils_imports_without_openai_key(self):
        original_key = os.environ.get('OPENAI_API_KEY')
        if 'OPENAI_API_KEY' in os.environ:
            del os.environ['OPENAI_API_KEY']

        try:
            reloaded = importlib.reload(ai_utils)
            self.assertIsNone(reloaded.get_openai_client())
        finally:
            if original_key is not None:
                os.environ['OPENAI_API_KEY'] = original_key
            importlib.reload(ai_utils)


class ArgumentTreeAnalysisTest(TestCase):
    def test_argument_analysis_models_and_helper_work(self):
        user = User.objects.create_user(username='logic_user', password='demo123')
        profile = UserProfile.objects.create(
            user=user,
            display_id='Logic_001',
            verification_status='UNVERIFIED',
            reputation=50.0,
            daily_ap=10,
        )
        topic = Topic.objects.create(
            title='Test logic argument',
            author=profile,
            status='ACTIVE',
            language='zh-hant',
            upvotes=1,
        )

        analysis = ai_utils.create_analysis_record(
            user=user,
            topic=topic,
            title='測試論證樹',
            text='前提一。前提二。因此結論。',
            source_url='https://example.com/article',
        )

        self.assertEqual(analysis.original_title, '測試論證樹')
        self.assertEqual(analysis.topic, topic)
        self.assertIn('dag_json', analysis.__dict__)

        root = ai_utils.build_argument_graph({
            'title': '測試論證樹',
            'nodes': [
                {'id': 'N1', 'node_text': '前提一', 'parent_id': None, 'relation_type': 'NONE'},
                {'id': 'N2', 'node_text': '前提二', 'parent_id': None, 'relation_type': 'NONE'},
                {'id': 'N3', 'node_text': '結論', 'parent_id': None, 'relation_type': 'AND'},
            ]
        })

        self.assertEqual(root['title'], '測試論證樹')
        self.assertEqual(len(root['nodes']), 3)

    def test_build_argument_graph_keeps_level_and_group_metadata(self):
        graph = ai_utils.build_argument_graph({
            'title': '分層論證樹',
            'nodes': [
                {'id': 'N1', 'node_text': '前提 A', 'parent_id': 'N3', 'relation_type': 'AND', 'level': 1, 'group_id': 'g1'},
                {'id': 'N2', 'node_text': '前提 B', 'parent_id': 'N3', 'relation_type': 'AND', 'level': 1, 'group_id': 'g1'},
                {'id': 'N3', 'node_text': '結論', 'parent_id': None, 'relation_type': 'NONE', 'level': 0},
            ]
        })

        self.assertEqual(graph['nodes'][0]['level'], 1)
        self.assertEqual(graph['nodes'][0]['group_id'], 'g1')
        self.assertEqual(graph['nodes'][2]['level'], 0)

    def test_logic_lab_home_lists_public_analyses_by_view_count(self):
        user = User.objects.create_user(username='logic_home_user', password='demo123')
        profile = UserProfile.objects.create(
            user=user,
            display_id='LogicHome_001',
            verification_status='DEMO_VERIFIED',
            reputation=60.0,
            daily_ap=10,
        )

        first = ai_utils.create_analysis_record(
            user=user,
            topic=None,
            title='熱門長文',
            text='這是一篇熱門長文。',
            source_url='https://example.com/1',
        )
        mark_analysis_successful(first)
        first.is_public = True
        first.view_count = 40
        first.save(update_fields=['is_public', 'view_count'])

        second = ai_utils.create_analysis_record(
            user=user,
            topic=None,
            title='較冷門長文',
            text='這是一篇較冷門長文。',
            source_url='https://example.com/2',
        )
        mark_analysis_successful(second)
        second.is_public = True
        second.view_count = 10
        second.save(update_fields=['is_public', 'view_count'])

        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'zh-hant'
        client.force_login(user)
        response = client.get('/logic-lab/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '開始長文解剖')
        self.assertContains(response, '熱門長文')
        self.assertContains(response, '/logic-lab/new/')
        self.assertLess(response.context['public_analyses'][1].view_count, response.context['public_analyses'][0].view_count)

    def test_analysis_output_language_follows_ui_language(self):
        analysis = ai_utils.create_analysis_record(
            user=None,
            topic=None,
            title='',
            text='This is the source text for a long-form argument.',
            source_url='https://example.com/article',
            language='en',
        )

        self.assertEqual(analysis.language, 'en')
        self.assertEqual(analysis.original_title, 'Untitled argument tree')
        self.assertIn('English', ai_utils.get_analysis_language_label('en'))

    def test_logic_lab_home_and_public_detail_are_visible_without_login(self):
        user = User.objects.create_user(username='logic_public_guest', password='demo123')
        profile = UserProfile.objects.create(
            user=user,
            display_id='LogicPublic_001',
            verification_status='DEMO_VERIFIED',
            reputation=80.0,
            daily_ap=10,
        )

        public_analysis = ai_utils.create_analysis_record(
            user=user,
            topic=None,
            title='公開解剖示例',
            text='這是一篇公開的長文，供社區閱讀。',
            source_url='https://example.com/public-analysis',
        )
        mark_analysis_successful(public_analysis)
        public_analysis.is_public = True
        public_analysis.view_count = 7
        public_analysis.save(update_fields=['is_public', 'view_count'])

        client = Client(HTTP_HOST='localhost')
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'zh-hant'
        feed_response = client.get('/logic-lab/')
        self.assertEqual(feed_response.status_code, 200)
        self.assertContains(feed_response, '公開解剖示例')

        detail_response = client.get(f'/logic-lab/{public_analysis.id}/')
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, '公開解剖示例')

    def test_create_topic_prefills_from_analysis_and_links_back(self):
        user = User.objects.create_user(username='logic_link_user', password='demo123')
        profile = UserProfile.objects.create(
            user=user,
            display_id='LogicLink_001',
            verification_status='DEMO_VERIFIED',
            reputation=90.0,
            daily_ap=50,
        )

        analysis = ai_utils.create_analysis_record(
            user=user,
            topic=None,
            title='論證鏈條：是否應該關閉甘迺迪中心',
            text='長文內容示例。前提一。前提二。因此，結論是需要改革。',
            source_url='https://example.com/link-demo',
        )

        client = Client(HTTP_HOST='localhost')
        client.force_login(user)

        response = client.get(f'/topic/create/?analysis_id={analysis.id}')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '論證鏈條：是否應該關閉甘迺迪中心')

        post_response = client.post('/topic/create/', {
            'title': '論證鏈條：是否應該關閉甘迺迪中心',
            'support_reason': '',
            'source_url': 'https://example.com/link-demo',
            'evidence_level': '0',
            'analysis_id': str(analysis.id),
            'force_submit': 'true',
            'temp_embedding': '',
            'ai_warning_tag': '',
            'ai_tags_json': '[]',
        })
        self.assertEqual(post_response.status_code, 302)

        created_topic = Topic.objects.filter(title='論證鏈條：是否應該關閉甘迺迪中心').order_by('-id').first()
        self.assertIsNotNone(created_topic)
        analysis.refresh_from_db()
        self.assertEqual(analysis.topic_id, created_topic.id)

    def test_argument_node_matching_links_similar_existing_topic(self):
        user = User.objects.create_user(username='logic_match_user', password='demo123')
        profile = UserProfile.objects.create(user=user, display_id='LogicMatch_001')
        topic = Topic.objects.create(
            title='甘迺迪中心主要設施需要立即翻修',
            author=profile,
            language='zh-hant',
            status='ACTIVE',
        )
        analysis = ArticleAnalysis.objects.create(
            user=user,
            original_title='匹配測試',
            original_text='測試文章',
            language='zh-hant',
            status='COMPLETED',
        )
        node = ArgumentNode.objects.create(
            analysis=analysis,
            node_id='N1',
            node_text='資料指出甘迺迪中心主要設施需要立即翻修，因此必須取得修繕資金。',
        )

        ai_utils.match_argument_nodes_to_topics(analysis)
        node.refresh_from_db()

        self.assertEqual(node.matched_topic, topic)
        self.assertGreaterEqual(node.match_similarity, 46)

    def test_node_topic_state_uses_votes_and_disproven_verdict(self):
        from topics.views.analysis import _build_node_topic_states

        owner = User.objects.create_user(username='logic_state_owner', password='demo123')
        owner_profile = UserProfile.objects.create(user=owner, display_id='LogicStateOwner')
        supporter = User.objects.create_user(username='logic_state_supporter', password='demo123')
        supporter_profile = UserProfile.objects.create(user=supporter, display_id='LogicStateSupporter')
        supported_topic = Topic.objects.create(
            title='社區支持的既有議題',
            author=owner_profile,
            language='zh-hant',
            status='ACTIVE',
            upvotes=2,
        )
        VoteRecord.objects.create(user=supporter_profile, topic=supported_topic)
        disproven_topic = Topic.objects.create(
            title='已被法庭證偽的既有議題',
            author=owner_profile,
            language='zh-hant',
            status='DISPROVEN',
        )
        analysis = ArticleAnalysis.objects.create(
            user=owner,
            original_title='狀態測試',
            original_text='測試文章',
            language='zh-hant',
            status='COMPLETED',
            dag_json={'nodes': []},
        )
        ArgumentNode.objects.create(
            analysis=analysis,
            node_id='SUPPORTED',
            node_text=supported_topic.title,
            matched_topic=supported_topic,
        )
        ArgumentNode.objects.create(
            analysis=analysis,
            node_id='DISPROVEN',
            node_text=disproven_topic.title,
            matched_topic=disproven_topic,
        )
        ArgumentNode.objects.create(
            analysis=analysis,
            node_id='UNMATCHED',
            node_text='沒有相似議題的論點',
        )

        with translation.override('zh-hant'):
            states = _build_node_topic_states(analysis)

        self.assertEqual(states['SUPPORTED']['state'], 'TRUE')
        self.assertEqual(states['SUPPORTED']['support_percentage'], 100)
        self.assertEqual(states['DISPROVEN']['state'], 'FALSE')
        self.assertEqual(states['UNMATCHED']['label'], '尚無相關議題')

    def test_create_topic_from_node_binds_new_topic_to_argument_node(self):
        user = User.objects.create_user(username='logic_node_link_user', password='demo123')
        UserProfile.objects.create(
            user=user,
            display_id='LogicNodeLink',
            verification_status='DEMO_VERIFIED',
            reputation=90.0,
            daily_ap=50,
        )
        analysis = ArticleAnalysis.objects.create(
            user=user,
            original_title='節點建立測試',
            original_text='測試文章',
            language='zh-hant',
            status='COMPLETED',
        )
        node = ArgumentNode.objects.create(
            analysis=analysis,
            node_id='N_CREATE',
            node_text='由論點建立的新議題',
        )
        client = Client(HTTP_HOST='localhost')
        client.force_login(user)

        response = client.get(
            f'/topic/create/?analysis_id={analysis.id}&node_id={node.node_id}'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, node.node_text)

        response = client.post('/topic/create/', {
            'title': node.node_text,
            'support_reason': '',
            'source_url': '',
            'evidence_level': '0',
            'analysis_id': str(analysis.id),
            'node_id': node.node_id,
            'force_submit': 'true',
            'temp_embedding': '',
            'ai_warning_tag': '',
            'ai_tags_json': '[]',
        })

        self.assertEqual(response.status_code, 302)
        node.refresh_from_db()
        self.assertIsNotNone(node.matched_topic_id)
        self.assertEqual(node.matched_topic.title, node.node_text)


class PhaseOneUpgradeTests(TestCase):
    def create_profile(self, username, ap=10, reputation=60):
        user = User.objects.create_user(username=username, password='demo123')
        profile = UserProfile.objects.create(
            user=user,
            display_id=username,
            verification_status='DEMO_VERIFIED',
            reputation=reputation,
            daily_ap=ap,
        )
        return profile

    def test_vote_prevents_duplicate_and_self_vote(self):
        author = self.create_profile('vote_author')
        voter = self.create_profile('vote_voter')
        topic = Topic.objects.create(title='Vote target', author=author, status='ACTIVE', upvotes=1)

        client = Client()
        client.force_login(voter.user)
        response = client.get(reverse('topic_vote', args=[topic.id, 'up']))
        self.assertEqual(response.status_code, 302)
        topic.refresh_from_db()
        voter.refresh_from_db()
        self.assertEqual(topic.upvotes, 2)
        self.assertEqual(voter.daily_ap, 9)
        self.assertTrue(VoteRecord.objects.filter(user=voter, topic=topic).exists())

        client.get(reverse('topic_vote', args=[topic.id, 'up']))
        topic.refresh_from_db()
        voter.refresh_from_db()
        self.assertEqual(topic.upvotes, 2)
        self.assertEqual(voter.daily_ap, 9)

        client.force_login(author.user)
        self_vote = client.get(reverse('topic_vote', args=[topic.id, 'up']))
        self.assertEqual(self_vote.status_code, 302)
        topic.refresh_from_db()
        author.refresh_from_db()
        self.assertEqual(topic.upvotes, 2)
        self.assertEqual(author.daily_ap, 10)

    def test_database_vote_constraint_rejects_duplicate_record(self):
        author = self.create_profile('constraint_author')
        voter = self.create_profile('constraint_voter')
        topic = Topic.objects.create(title='Constraint target', author=author, status='ACTIVE')
        VoteRecord.objects.create(user=voter, topic=topic)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                VoteRecord.objects.create(user=voter, topic=topic)

    def test_subtopic_discussion_totals_are_aggregated_in_detail_context(self):
        author = self.create_profile('discussion_author')
        parent = Topic.objects.create(title='Parent', author=author, status='ACTIVE')
        subtopic = Topic.objects.create(title='Subtopic', author=author, status='ACTIVE')
        support_source = Topic.objects.create(title='Support', author=author, status='ARGUMENT', upvotes=3)
        oppose_source = Topic.objects.create(title='Oppose', author=author, status='ARGUMENT', upvotes=2)
        Relation.objects.create(source=support_source, target=subtopic, relation_type='SUPPORT')
        Relation.objects.create(source=oppose_source, target=subtopic, relation_type='OPPOSE')
        Relation.objects.create(source=subtopic, target=parent, relation_type='SUPPORT')

        response = Client().get(reverse('topic_detail', args=[parent.id]))
        rel = next(r for r in response.context['supports'] if r.source_id == subtopic.id)
        self.assertEqual(rel.source.total_support_score, 3)
        self.assertEqual(rel.source.total_oppose_score, 2)
        self.assertContains(response, 'Under Discussion')
        self.assertContains(response, 'View subtopic discussion')

    def test_region_logs_and_recent_region_profile_states(self):
        profile = self.create_profile('region_user')
        client = Client(HTTP_HOST='localhost')
        client.force_login(profile.user)

        create_response = client.post(reverse('create_topic'), {
            'title': 'Region test topic',
            'support_reason': '',
            'source_url': '',
            'evidence_level': '0',
            'force_submit': 'true',
            'temp_embedding': '',
            'ai_warning_tag': '',
            'ai_tags_json': '[]',
        }, HTTP_CF_IPCOUNTRY='CA')
        self.assertEqual(create_response.status_code, 302)
        self.assertTrue(UserPostRegionLog.objects.filter(user=profile, country_code='CA').exists())

        profile_response = client.get(reverse('profile'))
        self.assertFalse(profile_response.context['recent_post_regions']['unknown'])
        self.assertEqual(profile_response.context['recent_post_regions']['codes'], ['CA'])
        self.assertFalse(profile_response.context['recent_post_regions']['multiple'])

        UserPostRegionLog.objects.create(user=profile, country_code='TW')
        profile_response = client.get(reverse('profile'))
        self.assertTrue(profile_response.context['recent_post_regions']['multiple'])
        self.assertEqual(profile_response.context['recent_post_regions']['codes'], ['CA', 'TW'])

        unknown_profile = self.create_profile('unknown_region_user')
        unknown_response = Client().get(reverse('public_profile', args=[unknown_profile.id]))
        self.assertTrue(unknown_response.context['recent_post_regions']['unknown'])

    def test_argument_post_records_region_and_daily_snapshot_updates_net(self):
        author = self.create_profile('snapshot_author')
        poster = self.create_profile('snapshot_poster', ap=10)
        parent = Topic.objects.create(title='Snapshot parent', author=author, status='ACTIVE')
        client = Client(HTTP_HOST='localhost')
        client.force_login(poster.user)

        response = client.post(reverse('topic_detail', args=[parent.id]), {
            'stance': 'SUPPORT',
            'content': 'Snapshot support argument',
            'source_url': '',
            'evidence_level': '0',
            'force_submit': 'true',
            'temp_embedding': '',
            'ai_warning_tag': '',
            'evidence_level': '0',
            'source_url': '',
            'ai_tags_json': '[]',
        }, HTTP_X_TEST_COUNTRY='US')
        self.assertEqual(response.status_code, 302)
        self.assertTrue(UserPostRegionLog.objects.filter(user=poster, country_code='US').exists())

        argument = Relation.objects.get(target=parent).source
        argument.upvotes = 4
        argument.save(update_fields=['upvotes'])
        opposition = Topic.objects.create(title='Oppose', author=author, status='ARGUMENT', upvotes=1)
        Relation.objects.create(source=opposition, target=parent, relation_type='OPPOSE')
        from topics.views.core import record_topic_daily_snapshot
        snapshot = record_topic_daily_snapshot(parent)
        self.assertEqual(snapshot.support_votes, 4)
        self.assertEqual(snapshot.oppose_votes, 1)
        self.assertEqual(snapshot.net_support, 3)


class EnglishUiTranslationTest(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='english_demo_owner', password='demo123')
        self.owner_profile = UserProfile.objects.create(
            user=self.owner,
            display_id='EnglishDemoOwner',
            verification_status='DEMO_VERIFIED',
            reputation=70.0,
            daily_ap=10,
        )
        self.supporter = User.objects.create_user(username='english_demo_supporter', password='demo123')
        self.supporter_profile = UserProfile.objects.create(
            user=self.supporter,
            display_id='EnglishDemoSupporter',
            verification_status='DEMO_VERIFIED',
            reputation=65.0,
            daily_ap=10,
        )
        self.title = 'Should Libraries Remain Open as Cooling Centers During Heat Alerts?'
        self.nodes = [
            {
                'id': 'N1',
                'node_text': 'The city should keep public libraries open as cooling centers during extreme-heat alerts.',
                'parent_id': None,
                'relation_type': 'NONE',
            },
            {
                'id': 'N2',
                'node_text': 'Library branches cannot safely serve as cooling centers during heat alerts.',
                'parent_id': 'N1',
                'relation_type': 'AND',
                'group_id': 'root-and',
            },
            {
                'id': 'N3',
                'node_text': 'Several branches are within walking distance of neighborhoods with limited access to private transport.',
                'parent_id': 'N1',
                'relation_type': 'AND',
                'group_id': 'root-and',
            },
            {
                'id': 'N4',
                'node_text': 'One branch lacks a step-free entrance, limiting access for some residents.',
                'parent_id': 'N2',
                'relation_type': 'OR',
                'group_id': 'safety-or',
            },
            {
                'id': 'N5',
                'node_text': 'The city has not published a staffing plan for operating branches during heat alerts.',
                'parent_id': 'N2',
                'relation_type': 'OR',
                'group_id': 'safety-or',
            },
            {
                'id': 'N6',
                'node_text': 'A draft staffing plan estimates that existing staff could cover the extended hours.',
                'parent_id': 'N5',
                'relation_type': 'AND',
                'group_id': 'staffing-and',
            },
        ]
        topics = {
            'N2': Topic.objects.create(
                title=self.nodes[1]['node_text'],
                author=self.owner_profile,
                language='en',
                status='DISPROVEN',
            ),
            'N3': Topic.objects.create(
                title=self.nodes[2]['node_text'],
                author=self.owner_profile,
                language='en',
                status='ACTIVE',
                upvotes=1,
            ),
            'N5': Topic.objects.create(
                title=self.nodes[4]['node_text'],
                author=self.owner_profile,
                language='en',
                status='ACTIVE',
            ),
        }
        VoteRecord.objects.create(user=self.supporter_profile, topic=topics['N3'])
        self.analysis = ArticleAnalysis.objects.create(
            user=self.owner,
            original_title=self.title,
            original_text=(
                'The city should keep public libraries open as cooling centers during extreme-heat alerts. '
                'Several branches are within walking distance of neighborhoods with limited access to private '
                'transport. Critics argue that branches cannot safely serve as cooling centers because one '
                'location lacks a step-free entrance. The city has not published an operating plan, although '
                'a draft estimates existing staff could cover extended hours.'
            ),
            language='en',
            dag_json={'title': self.title, 'nodes': self.nodes},
            root_summary=self.nodes[0]['node_text'],
            status='COMPLETED',
            is_public=True,
        )
        created_nodes = {}
        for order, node_data in enumerate(self.nodes):
            parent = created_nodes.get(node_data.get('parent_id'))
            node = ArgumentNode.objects.create(
                analysis=self.analysis,
                node_id=node_data['id'],
                parent=parent,
                node_text=node_data['node_text'],
                node_type='CONCLUSION' if parent is None else 'PREMISE',
                relation_type=node_data['relation_type'],
                matched_topic=topics.get(node_data['id']),
                order=order,
            )
            created_nodes[node_data['id']] = node

        self.client = Client(HTTP_HOST='localhost')
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'

    def assert_no_chinese_ui_text(self, response):
        html = response.content.decode('utf-8')
        visible = re.sub(r'<!--.*?-->', '', html, flags=re.DOTALL)
        visible = re.sub(r'<(script|style)\b[^>]*>.*?</\1>', '', visible, flags=re.DOTALL | re.IGNORECASE)
        visible = re.sub(r'<[^>]+>', ' ', visible)
        matches = list(re.finditer(r'[\u3400-\u9fff]', visible))
        excerpts = [
            visible[max(0, match.start() - 40):match.start() + 40]
            for match in matches[:5]
        ]
        self.assertFalse(matches, f"Chinese UI text remains: {excerpts!r}")

    def test_default_language_is_english_without_a_language_cookie(self):
        client = Client(HTTP_HOST='localhost')
        response = client.get('/', HTTP_ACCEPT_LANGUAGE='zh-TW,zh;q=0.9')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.wsgi_request.LANGUAGE_CODE, 'en')
        self.assertContains(response, 'Logic Lab')
        self.assert_no_chinese_ui_text(response)

    def test_home_list_and_english_demo_detail_have_no_chinese_ui_text(self):
        for url in (
            '/',
            '/logic-lab/',
            f'/logic-lab/{self.analysis.id}/',
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assert_no_chinese_ui_text(response)

        detail_response = self.client.get(f'/logic-lab/{self.analysis.id}/')
        html = detail_response.content.decode('utf-8')
        for script_id in ('logic-i18n', 'node-topic-states'):
            script = re.search(
                rf'<script id="{script_id}" type="application/json">(.*?)</script>',
                html,
                flags=re.DOTALL,
            )
            self.assertIsNotNone(script)
            payload = json.loads(script.group(1))
            self.assertNotRegex(json.dumps(payload, ensure_ascii=False), r'[\u3400-\u9fff]')

        node_states = json.loads(re.search(
            r'<script id="node-topic-states" type="application/json">(.*?)</script>',
            html,
            flags=re.DOTALL,
        ).group(1))
        self.assertIn('Under discussion', [state['label'] for state in node_states.values()])
        self.assertIn('No related topic', [state['label'] for state in node_states.values()])


class TopicDetailLocalizationAndStatsTest(TestCase):
    def setUp(self):
        self.author_user = User.objects.create_user(username='detail_author')
        self.author = UserProfile.objects.create(
            user=self.author_user,
            display_id='DetailAuthor',
            verification_status='DEMO_VERIFIED',
            reputation=50,
            daily_ap=10,
        )
        self.argument_user = User.objects.create_user(username='detail_argument_author')
        self.argument_author = UserProfile.objects.create(
            user=self.argument_user,
            display_id='ArgumentAuthor',
            verification_status='UNVERIFIED',
            reputation=45,
            daily_ap=5,
        )
        self.topic = Topic.objects.create(
            title='A topic for localization and vote statistics',
            author=self.author,
            status='ACTIVE',
            language='zh-hant',
            upvotes=1,
            motion_fallacy=2,
            motion_ambiguous=1,
        )
        self.supporting_argument = Topic.objects.create(
            title='A supporting argument',
            author=self.argument_author,
            status='ARGUMENT',
            language='zh-hant',
            upvotes=52,
        )
        Relation.objects.create(
            source=self.supporting_argument,
            target=self.topic,
            relation_type='SUPPORT',
        )
        self.english_topic = Topic.objects.create(
            title='A resonant English topic',
            author=self.author,
            status='ACTIVE',
            language='en',
        )
        WormholeLink.objects.create(
            topic_a=self.topic,
            topic_b=self.english_topic,
            similarity_score=0.9,
        )
        self.client = Client(HTTP_HOST='localhost')
        self.url = f'/topic/{self.topic.id}/'

    def assert_no_chinese_ui_text(self, response):
        html = response.content.decode('utf-8')
        visible = re.sub(r'<!--.*?-->', '', html, flags=re.DOTALL)
        visible = re.sub(
            r'<(script|style)\b[^>]*>.*?</\1>',
            '',
            visible,
            flags=re.DOTALL | re.IGNORECASE,
        )
        visible = re.sub(r'<[^>]+>', ' ', visible)
        matches = list(re.finditer(r'[\u3400-\u9fff]', visible))
        excerpts = [
            visible[max(0, match.start() - 40):match.start() + 40]
            for match in matches[:5]
        ]
        self.assertFalse(matches, f'Chinese UI text remains: {excerpts!r}')

    def test_detail_page_switches_between_english_and_traditional_chinese(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        english_response = self.client.get(self.url)
        self.assertEqual(english_response.status_code, 200)
        self.assertEqual(english_response.wsgi_request.LANGUAGE_CODE, 'en')
        for label in (
            'Back to Home',
            'Upvotes',
            'Downvotes',
            'Motions: 3',
            'Active Discussion',
            'Post Viewpoint',
            'Supporting Evidence',
            'Opposing Views',
            'Cross-language resonance detected!',
            'Unverified user',
            'Demo verified',
            '[English]',
        ):
            with self.subTest(language='en', label=label):
                self.assertContains(english_response, label)
        self.assert_no_chinese_ui_text(english_response)

        switch_response = self.client.post(
            '/i18n/setlang/',
            {'language': 'zh-hant', 'next': self.url},
        )
        self.assertEqual(switch_response.status_code, 302)
        self.assertEqual(
            switch_response.cookies[settings.LANGUAGE_COOKIE_NAME].value,
            'zh-hant',
        )
        chinese_response = self.client.get(self.url)
        self.assertEqual(chinese_response.status_code, 200)
        self.assertEqual(chinese_response.wsgi_request.LANGUAGE_CODE, 'zh-hant')
        for label in (
            '返回首頁',
            '支持票',
            '反對票',
            '動議請求:',
            '活躍討論中',
            '發表觀點',
            '支持證據',
            '反對觀點',
            '發現跨語言共鳴！',
            '未認證用戶',
            '已完成 Demo 認證',
            '[英語]',
        ):
            with self.subTest(language='zh-hant', label=label):
                self.assertContains(chinese_response, label)
        for english_label in ('Back to Home', 'Upvotes', 'Downvotes', 'Active Discussion'):
            with self.subTest(language='zh-hant', label=english_label):
                self.assertNotContains(chinese_response, english_label)

    def test_detail_page_aggregates_votes_and_renders_exact_green_share(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['stats']['support_votes'], 52)
        self.assertEqual(response.context['stats']['oppose_votes'], 0)
        self.assertEqual(response.context['stats']['total_motions'], 3)
        self.assertEqual(response.context['stats']['support_percentage'], 100)
        self.assertEqual(response.context['stats']['oppose_percentage'], 0)
        html = response.content.decode('utf-8')
        self.assertRegex(html, r'class="stats-bar-support" style="width: 100%;"')
        self.assertRegex(html, r'class="stats-bar-oppose" style="width: 0%;"')

    def test_detail_page_uses_neutral_bar_when_there_are_no_votes(self):
        zero_topic = Topic.objects.create(
            title='A topic with no argument votes',
            author=self.author,
            status='ACTIVE',
            language='zh-hant',
        )
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        response = self.client.get(f'/topic/{zero_topic.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['stats']['total_votes'], 0)
        html = response.content.decode('utf-8')
        self.assertRegex(html, r'<div class="stats-bar-container">\s*</div>')
        self.assertIn('background-color: #eee;', html)


class HomepageTopicStatsTest(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='homepage_stats_author')
        self.author = UserProfile.objects.create(
            user=user,
            display_id='HomepageAuthor',
            verification_status='DEMO_VERIFIED',
            reputation=50,
            daily_ap=10,
        )
        self.topic = Topic.objects.create(
            title='A topic with supporting votes',
            author=self.author,
            status='ACTIVE',
            language='zh-hant',
        )
        self.supporting_argument = Topic.objects.create(
            title='A popular supporting argument',
            author=self.author,
            status='ARGUMENT',
            language='zh-hant',
            upvotes=52,
        )
        Relation.objects.create(
            source=self.supporting_argument,
            target=self.topic,
            relation_type='SUPPORT',
        )
        self.tag = Tag.objects.create(name='人工智能', language='zh-hant')
        self.topic.tags.add(self.tag)
        self.client = Client(HTTP_HOST='localhost')
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'zh-hant'

    def test_hot_topic_shows_vote_counts_and_full_green_bar(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        topic = next(item for item in response.context['hot_topics'] if item.pk == self.topic.pk)
        self.assertEqual(topic.total_support, 52)
        self.assertEqual(topic.total_oppose, 0)
        self.assertEqual(topic.support_percentage, 100)
        self.assertEqual(topic.oppose_percentage, 0)
        html = response.content.decode('utf-8')
        self.assertContains(response, '支持票: 52')
        self.assertContains(response, '反對票: 0')
        self.assertRegex(html, r'class="stats-bar-support" style="width: 100%;"')
        self.assertRegex(html, r'class="stats-bar-oppose" style="width: 0%;"')

        card_start = html.index(f'href="/topic/{self.topic.pk}/" class="topic-title"')
        card_end = html.index('</div>', html.index('class="stats-bar-container"', card_start))
        card_html = html[card_start:card_end]
        self.assertIn('#人工智能', card_html)
        self.assertNotIn('進入討論', card_html)
        self.assertNotIn('查看凍結詳情', card_html)
        self.assertNotIn(f'▲ {topic.total_support}', card_html)

    def test_hot_topic_uses_neutral_bar_when_it_has_no_argument_votes(self):
        zero_topic = Topic.objects.create(
            title='A topic without any argument votes',
            author=self.author,
            status='ACTIVE',
            language='zh-hant',
        )

        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        topic = next(item for item in response.context['hot_topics'] if item.pk == zero_topic.pk)
        self.assertEqual(topic.total_votes, 0)
        html = response.content.decode('utf-8')
        self.assertRegex(html, r'<div class="stats-bar-container">\s*</div>')
        self.assertIn('background-color: #e5e7eb;', html)
