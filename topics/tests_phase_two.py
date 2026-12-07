import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.conf import settings
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from topics.ai_utils import build_argument_graph
from topics.models import (
    ArticleAnalysis,
    CaseAssignment,
    JuryTrial,
    JuryVote,
    MotionRecord,
    Relation,
    ReputationLog,
    SitePhaseConfig,
    Topic,
    UserProfile,
    VoteRecord,
)


def mocked_openai_client():
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=json.dumps({
                        'title': 'Analysis',
                        'nodes': [{
                            'id': 'N1',
                            'node_text': 'A test conclusion',
                            'parent_id': None,
                            'relation_type': 'NONE',
                            'node_status': 'UNKNOWN',
                        }],
                    }),
                ),
            ),
        ],
    )
    return client


class OpenRouterCallbackViewTests(TestCase):
    def test_callback_route_is_slash_terminated_and_not_cached(self):
        callback_url = reverse('openrouter_callback')
        self.assertTrue(callback_url.endswith('/'))

        response = Client().get(callback_url)

        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response['Referrer-Policy'], 'no-referrer')
        self.assertContains(response, 'data-return-url="/logic-lab/"')


class OpenRouterProxyTests(TestCase):
    def setUp(self):
        SitePhaseConfig.objects.update_or_create(pk=1, defaults={'phase': 'NORMAL'})
        self.user = User.objects.create_user(username='router-user', password='test-password')
        self.profile = UserProfile.objects.create(
            user=self.user,
            display_id='router-user',
            verification_status='DEMO_VERIFIED',
            daily_ai_count=10,
        )
        self.client = Client()
        self.client.force_login(self.user)
        self.endpoint = reverse('logic_lab_api')
        self.payload = {'text': 'A short article to analyze.', 'title': 'Test'}

    def test_user_key_uses_openrouter_and_bypasses_site_quota(self):
        ai_client = mocked_openai_client()
        with patch('topics.ai_utils.OpenAI', return_value=ai_client) as openai, patch.dict(
            'os.environ',
            {'OPENAI_API_KEY': 'site-key'},
        ):
            response = self.client.post(
                self.endpoint,
                data=json.dumps(self.payload),
                content_type='application/json',
                HTTP_X_USER_OPENROUTER_KEY='user-router-key',
                HTTP_X_USER_OPENROUTER_MODEL='openai/gpt-4o-mini',
            )

        self.assertEqual(response.status_code, 200)
        openai.assert_called_once_with(
            api_key='user-router-key',
            base_url='https://openrouter.ai/api/v1',
        )
        self.assertEqual(
            ai_client.chat.completions.create.call_args.kwargs['model'],
            'openai/gpt-4o-mini',
        )
        self.assertEqual(
            ai_client.chat.completions.create.call_args.kwargs['response_format'],
            {'type': 'json_object'},
        )
        self.assertGreaterEqual(ai_client.chat.completions.create.call_args.kwargs['timeout'], 60)
        self.assertEqual(ai_client.chat.completions.create.call_args.kwargs['max_tokens'], 2500)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.daily_ai_count, 10)
        analysis = ArticleAnalysis.objects.get()
        self.assertEqual(analysis.model_used, 'openai/gpt-4o-mini')

    def test_blank_title_uses_generated_title_and_prompt_defines_support_direction(self):
        ai_client = mocked_openai_client()
        generated_title = '這是一個超過二十五字的模型生成分析標題並且還有額外補充內容'
        ai_client.chat.completions.create.return_value.choices[0].message.content = json.dumps({
            'title': generated_title,
            'root_claim_id': 'R',
            'claims': [{
                'id': 'R',
                'text': 'The policy affected overseas markets.',
            }],
            'inferences': [],
        })

        with patch('topics.ai_utils.OpenAI', return_value=ai_client):
            response = self.client.post(
                self.endpoint,
                data=json.dumps({'text': 'A short article to analyze.'}),
                content_type='application/json',
                HTTP_X_USER_OPENROUTER_KEY='user-router-key',
            )

        self.assertEqual(response.status_code, 200)
        expected_title = generated_title[:25]
        self.assertEqual(response.json()['title'], expected_title)
        self.assertEqual(ArticleAnalysis.objects.get().original_title, expected_title)

        prompt = ai_client.chat.completions.create.call_args.kwargs['messages'][0]['content']
        self.assertIn('"root_claim_id"', prompt)
        self.assertIn('"claims"', prompt)
        self.assertIn('"premises"', prompt)
        self.assertIn('Do not output parent_id or level', prompt)
        self.assertIn('Never include root_claim_id in the premises', prompt)
        self.assertIn('Do not leave a branch disconnected from the root', prompt)

    def test_analysis_lab_exposes_openrouter_model_choices(self):
        response = self.client.get(reverse('logic_lab_form'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "const defaultModel = 'openai/gpt-4o';")
        self.assertContains(response, 'openai/gpt-4o-mini')
        self.assertContains(response, 'openai/gpt-4o')
        self.assertContains(response, 'anthropic/claude-3.7-sonnet')
        self.assertContains(response, 'google/gemini-2.0-flash-001')
        self.assertContains(response, 'deepseek/deepseek-chat')
        self.assertContains(response, 'id="openrouter-model-control" class="model-picker" hidden')
        self.assertNotContains(response, 'anthropic/claude-sonnet-4')
        self.assertNotContains(response, 'google/gemini-2.5-flash')

    def test_non_openai_model_parses_fenced_json_without_response_format(self):
        ai_client = mocked_openai_client()
        model_response = {
            'title': 'Fenced response',
            'root_claim_id': 'root',
            'claims': [{'id': 'root', 'text': 'The root claim is complete.'}],
            'inferences': [],
        }
        ai_client.chat.completions.create.return_value.choices[0].message.content = (
            'Here is the result:\n```json\n'
            + json.dumps(model_response)
            + '\n```\nThe analysis is complete.'
        )

        with patch('topics.ai_utils.OpenAI', return_value=ai_client):
            response = self.client.post(
                self.endpoint,
                data=json.dumps(self.payload),
                content_type='application/json',
                HTTP_X_USER_OPENROUTER_KEY='user-router-key',
                HTTP_X_USER_OPENROUTER_MODEL='anthropic/claude-sonnet-4',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['dag_json']['nodes'][0]['id'], 'root')
        call_args = ai_client.chat.completions.create.call_args.kwargs
        self.assertEqual(call_args['model'], 'anthropic/claude-sonnet-4')
        self.assertNotIn('response_format', call_args)
        self.assertGreaterEqual(call_args['timeout'], 60)
        self.assertEqual(call_args['max_tokens'], 2500)

    def test_failed_openrouter_request_exposes_sanitized_error(self):
        secret_key = 'sk-or-v1-sensitive-secret-123456'

        class InsufficientCreditsError(Exception):
            status_code = 402
            body = {'error': {'message': f'Insufficient credits for {secret_key}'}}

        ai_client = mocked_openai_client()
        ai_client.chat.completions.create.side_effect = InsufficientCreditsError()
        with patch('topics.ai_utils.OpenAI', return_value=ai_client):
            response = self.client.post(
                self.endpoint,
                data=json.dumps(self.payload),
                content_type='application/json',
                HTTP_X_USER_OPENROUTER_KEY=secret_key,
                HTTP_X_USER_OPENROUTER_MODEL='anthropic/claude-sonnet-4',
            )

        self.assertEqual(response.status_code, 502)
        self.assertIn('HTTP 402', response.json()['error'])
        self.assertIn('Insufficient credits', response.json()['error'])
        self.assertNotIn(secret_key, response.content.decode('utf-8'))
        analysis = ArticleAnalysis.objects.get()
        self.assertEqual(analysis.status, 'FAILED')
        self.assertEqual(analysis.dag_json['error'], response.json()['error'])


class CausalClaimCompilationTests(TestCase):
    def setUp(self):
        SitePhaseConfig.objects.update_or_create(pk=1, defaults={'phase': 'NORMAL'})
        self.user = User.objects.create_user(username='router-user', password='test-password')
        self.profile = UserProfile.objects.create(
            user=self.user,
            display_id='router-user',
            verification_status='DEMO_VERIFIED',
            daily_ai_count=10,
        )
        self.client = Client()
        self.client.force_login(self.user)
        self.endpoint = reverse('logic_lab_api')
        self.payload = {'text': 'A short article to analyze.', 'title': 'Test'}

    def test_and_chain_compiles_to_correct_parent_direction_and_levels(self):
        graph = build_argument_graph({
            'title': 'Causal chain',
            'root_claim_id': 'root',
            'claims': [
                {'id': 'a', 'text': 'A is true.'},
                {'id': 'b', 'text': 'B is true.'},
                {'id': 'c', 'text': 'C follows from A and B.'},
                {'id': 'd', 'text': 'D follows from C.'},
                {'id': 'root', 'text': 'The article establishes the root conclusion.'},
            ],
            'inferences': [
                {'premises': ['a', 'b'], 'logic': 'AND', 'conclusion': 'c'},
                {'premises': ['c'], 'logic': 'AND', 'conclusion': 'd'},
                {'premises': ['d'], 'logic': 'AND', 'conclusion': 'root'},
            ],
        })
        nodes = {node['id']: node for node in graph['nodes']}

        self.assertIsNone(nodes['root']['parent_id'])
        self.assertEqual(nodes['d']['parent_id'], 'root')
        self.assertEqual(nodes['c']['parent_id'], 'd')
        self.assertEqual(nodes['a']['parent_id'], 'c')
        self.assertEqual(nodes['b']['parent_id'], 'c')
        self.assertEqual([nodes[node_id]['level'] for node_id in ['root', 'd', 'c', 'a', 'b']], [0, 1, 2, 3, 3])
        self.assertEqual(nodes['a']['relation_type'], 'AND')
        self.assertEqual(nodes['b']['relation_type'], 'AND')
        self.assertEqual(nodes['a']['group_id'], nodes['b']['group_id'])
        self.assertTrue(nodes['a']['group_id'])
        self.assertNotEqual(nodes['d']['group_id'], nodes['c']['group_id'])

    def test_reused_premise_is_rendered_once(self):
        graph = build_argument_graph({
            'root_claim_id': 'root',
            'claims': [
                {'id': 'shared', 'text': 'The shared premise is true.'},
                {'id': 'left', 'text': 'The left result follows.'},
                {'id': 'right', 'text': 'The right result follows.'},
                {'id': 'root', 'text': 'Either result supports the conclusion.'},
            ],
            'inferences': [
                {'premises': ['left', 'right'], 'logic': 'OR', 'conclusion': 'root'},
                {'premises': ['shared'], 'logic': 'AND', 'conclusion': 'left'},
                {'premises': ['shared'], 'logic': 'AND', 'conclusion': 'right'},
            ],
        })
        shared_nodes = [
            node for node in graph['nodes']
            if node['node_text'] == 'The shared premise is true.'
        ]

        self.assertEqual(len(shared_nodes), 1)
        self.assertEqual(shared_nodes[0]['parent_id'], 'left')
        self.assertEqual(len({node['id'] for node in graph['nodes']}), len(graph['nodes']))

    def test_dirty_claims_are_deduplicated_and_islands_attach_to_the_root(self):
        graph = build_argument_graph({
            'root_claim_id': 'root',
            'claims': [
                {'id': 'root', 'text': 'The article establishes its central conclusion.'},
                {'id': 'branch', 'text': 'An isolated branch conclusion.'},
                {'id': 'branch-copy', 'text': '  An isolated   branch conclusion. '},
                {'id': 'leaf', 'text': 'A fact supports the branch conclusion.'},
                {'id': 'noise', 'text': 'A standalone noise statement.'},
            ],
            'inferences': [
                {'premises': ['root'], 'logic': 'OR', 'conclusion': 'branch'},
                {'premises': ['leaf'], 'logic': 'AND', 'conclusion': 'branch-copy'},
            ],
        })
        nodes = graph['nodes']
        nodes_by_id = {node['id']: node for node in nodes}

        self.assertEqual(len(nodes), 4)
        self.assertEqual(len({node['node_text'] for node in nodes}), len(nodes))
        self.assertEqual([node['id'] for node in nodes if node['parent_id'] is None], ['root'])
        self.assertEqual(nodes_by_id['branch']['parent_id'], 'root')
        self.assertEqual(nodes_by_id['leaf']['parent_id'], 'branch')
        self.assertEqual(nodes_by_id['noise']['parent_id'], 'root')
        self.assertNotIn('branch-copy', nodes_by_id)
        for node in nodes:
            current_id = node['id']
            visited = set()
            while current_id is not None:
                self.assertNotIn(current_id, visited)
                visited.add(current_id)
                current_id = nodes_by_id[current_id]['parent_id']
            self.assertIn('root', visited)

    def test_legacy_nodes_recompute_levels_and_break_cycles_and_orphans(self):
        graph = build_argument_graph({
            'nodes': [
                {'id': 'root', 'node_text': 'Root', 'parent_id': None, 'level': 99},
                {'id': 'child', 'node_text': 'Child', 'parent_id': 'root', 'level': 99},
                {'id': 'cycle-a', 'parent_id': 'cycle-b'},
                {'id': 'cycle-b', 'parent_id': 'cycle-a'},
                {'id': 'orphan', 'parent_id': 'missing'},
            ],
        })
        nodes = {node['id']: node for node in graph['nodes']}

        self.assertEqual(nodes['root']['level'], 0)
        self.assertEqual(nodes['child']['level'], 1)
        self.assertIsNone(nodes['orphan']['parent_id'])
        for node in nodes.values():
            parent_id = node['parent_id']
            self.assertTrue(parent_id is None or parent_id in nodes)
            visited = set()
            current_id = node['id']
            while current_id is not None:
                self.assertNotIn(current_id, visited)
                visited.add(current_id)
                current_id = nodes[current_id]['parent_id']

    def test_missing_user_key_uses_site_key_and_daily_quota(self):
        ai_client = mocked_openai_client()
        self.profile.daily_ai_count = 9
        self.profile.save(update_fields=['daily_ai_count'])

        with patch('topics.ai_utils.OpenAI', return_value=ai_client) as openai, patch.dict(
            'os.environ',
            {'OPENAI_API_KEY': 'site-key'},
        ):
            response = self.client.post(
                self.endpoint,
                data=json.dumps(self.payload),
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 200)
        openai.assert_called_once_with(api_key='site-key')
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.daily_ai_count, 10)

        response = self.client.post(
            self.endpoint,
            data=json.dumps(self.payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(ArticleAnalysis.objects.count(), 1)

    def test_short_topic_diagnostic_accepts_user_key_without_consuming_quota(self):
        with patch('topics.views.core.get_embedding', return_value=None), patch(
            'topics.views.core.find_similar_topics',
            return_value=[],
        ), patch(
            'topics.views.core.analyze_content',
            return_value={
                'is_valid_statement': True,
                'is_independent': True,
                'has_emotion': False,
                'has_fallacy': False,
                'is_injection': False,
                'tags': [],
            },
        ) as analyze:
            response = self.client.post(
                reverse('create_topic'),
                {'title': 'A sufficiently clear test statement.'},
                HTTP_X_USER_OPENROUTER_KEY='user-router-key',
            )

        self.assertEqual(response.status_code, 302)
        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.kwargs['user_api_key'], 'user-router-key')
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.daily_ai_count, 10)


class PrivateAnalysisHistoryTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='analysis-owner', password='test-password')
        self.owner_profile = UserProfile.objects.create(
            user=self.owner,
            display_id='analysis-owner',
            verification_status='DEMO_VERIFIED',
        )
        self.other_user = User.objects.create_user(username='analysis-viewer', password='test-password')
        self.other_profile = UserProfile.objects.create(
            user=self.other_user,
            display_id='analysis-viewer',
            verification_status='DEMO_VERIFIED',
        )
        self.private_analysis = ArticleAnalysis.objects.create(
            user=self.owner,
            original_title='Owner private analysis',
            original_text='Private source text.',
            language='en',
            status='COMPLETED',
            model_used='openai/gpt-4o',
            dag_json={
                'status': 'completed',
                'nodes': [{'id': 'root', 'node_text': 'Private conclusion.', 'parent_id': None}],
            },
        )
        ArticleAnalysis.objects.filter(pk=self.private_analysis.pk).update(
            created_at=timezone.now() - timedelta(days=1),
        )
        self.private_analysis.refresh_from_db()
        self.public_analysis = ArticleAnalysis.objects.create(
            user=self.owner,
            original_title='Owner public analysis',
            original_text='Public source text.',
            language='en',
            status='COMPLETED',
            is_public=True,
            model_used='openai/gpt-4o',
            dag_json={
                'status': 'completed',
                'nodes': [{'id': 'root', 'node_text': 'Public conclusion.', 'parent_id': None}],
            },
        )
        self.client = Client(HTTP_HOST='localhost')
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'

    def test_private_history_is_only_shown_to_owner(self):
        self.client.force_login(self.owner)
        home_response = self.client.get(reverse('logic_lab'))

        self.assertEqual(home_response.status_code, 200)
        self.assertContains(home_response, 'Owner private analysis')
        self.assertEqual(
            list(home_response.context['my_analyses']),
            [self.public_analysis, self.private_analysis],
        )
        self.assertEqual(list(home_response.context['public_analyses']), [self.public_analysis])

        profile_response = self.client.get(reverse('profile'))
        self.assertEqual(profile_response.status_code, 200)
        self.assertContains(profile_response, 'Owner private analysis')

        self.client.force_login(self.other_user)
        other_home = self.client.get(reverse('logic_lab'))
        self.assertNotContains(other_home, 'Owner private analysis')
        other_profile = self.client.get(reverse('public_profile', args=[self.owner_profile.pk]))
        self.assertNotContains(other_profile, 'Owner private analysis')
        self.assertContains(other_profile, 'Owner public analysis')

    def test_private_detail_is_denied_to_non_owners_and_anonymous_visitors(self):
        detail_url = reverse('logic_lab_detail', args=[self.private_analysis.id])

        self.assertEqual(Client().get(detail_url).status_code, 403)

        orphaned_analysis = ArticleAnalysis.objects.create(
            user=None,
            original_title='Orphaned private analysis',
            original_text='Private source text.',
            language='en',
            status='COMPLETED',
        )
        self.assertEqual(
            Client().get(reverse('logic_lab_detail', args=[orphaned_analysis.id])).status_code,
            403,
        )

        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(detail_url).status_code, 403)

        self.client.force_login(self.owner)
        detail_response = self.client.get(detail_url)
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, 'openai/gpt-4o')

    def test_owner_can_publish_with_post_and_public_report_is_visible_to_everyone(self):
        publish_url = reverse('logic_lab_make_public', args=[self.private_analysis.id])

        self.client.force_login(self.other_user)
        denied_response = self.client.post(publish_url, {'next': reverse('logic_lab')})
        self.assertEqual(denied_response.status_code, 403)
        self.private_analysis.refresh_from_db()
        self.assertFalse(self.private_analysis.is_public)

        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(publish_url).status_code, 405)
        response = self.client.post(
            publish_url,
            {'next': reverse('logic_lab')},
            follow=True,
        )

        self.assertRedirects(response, reverse('logic_lab'))
        self.private_analysis.refresh_from_db()
        self.assertTrue(self.private_analysis.is_public)
        self.assertContains(response, 'Report published successfully.')
        detail_response = self.client.get(reverse('logic_lab_detail', args=[self.private_analysis.id]))
        self.assertContains(detail_response, 'openai/gpt-4o')
        home_response = self.client.get(reverse('logic_lab'))
        self.assertContains(home_response, 'openai/gpt-4o')

    def test_failed_analysis_cannot_be_published_and_is_excluded_from_public_gallery(self):
        failed = ArticleAnalysis.objects.create(
            user=self.owner,
            original_title='Failed analysis',
            original_text='Source text.',
            language='en',
            status='FAILED',
            dag_json={'status': 'failed', 'error': 'HTTP 402 Insufficient credits'},
        )
        self.client.force_login(self.owner)

        detail_response = self.client.get(reverse('logic_lab_detail', args=[failed.id]))
        self.assertEqual(detail_response.status_code, 200)
        self.assertNotContains(detail_response, 'id="make-public-btn"')
        self.assertContains(detail_response, 'Analysis failed; this report cannot be published.')
        self.assertContains(detail_response, 'HTTP 402 Insufficient credits')

        publish_response = self.client.post(reverse('logic_lab_make_public', args=[failed.id]))
        self.assertEqual(publish_response.status_code, 400)
        self.assertEqual(
            publish_response.json()['error'],
            'Analysis failed; this report cannot be published.',
        )
        self.assertNotIn('is_public', publish_response.json())
        failed.refresh_from_db()
        self.assertFalse(failed.is_public)
        owner_home = self.client.get(reverse('logic_lab'))
        self.assertNotContains(
            owner_home,
            f'action="{reverse("logic_lab_make_public", args=[failed.id])}"',
        )

        failed.is_public = True
        failed.save(update_fields=['is_public'])
        public_visitor = Client()
        public_visitor.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        home_response = public_visitor.get(reverse('logic_lab'))
        self.assertNotContains(home_response, 'Failed analysis')


class PioneerPhaseTests(TestCase):
    def create_profile(self, username, **kwargs):
        user = User.objects.create_user(username=username, password='test-password')
        return UserProfile.objects.create(user=user, display_id=username, **kwargs)

    def setUp(self):
        SitePhaseConfig.objects.update_or_create(pk=1, defaults={'phase': 'NORMAL'})

    def test_ap_refresh_signup_and_jury_access_follow_manual_phase(self):
        config = SitePhaseConfig.objects.get(pk=1)
        config.phase = 'PIONEER'
        config.save(update_fields=['phase'])

        yesterday = timezone.now().date() - timedelta(days=1)
        verified = self.create_profile(
            'pioneer-ap',
            verification_status='DEMO_VERIFIED',
            reputation=50,
            daily_ap=1,
            last_active_date=yesterday,
        )
        verified.refresh_ap_if_needed()
        self.assertEqual(verified.daily_ap, 30)

        capped = self.create_profile(
            'pioneer-cap',
            verification_status='DEMO_VERIFIED',
            reputation=150,
            daily_ap=1,
            last_active_date=yesterday,
        )
        capped.refresh_ap_if_needed()
        self.assertEqual(capped.daily_ap, 60)

        unverified = self.create_profile(
            'pioneer-unverified',
            verification_status='UNVERIFIED',
            last_active_date=yesterday,
        )
        unverified.refresh_ap_if_needed()
        self.assertEqual(unverified.daily_ap, 15)

        client = Client()
        signup_response = client.post(reverse('signup'), {
            'username': 'new-pioneer',
            'password1': 'Unique-Pioneer-Pass-921!',
            'password2': 'Unique-Pioneer-Pass-921!',
        })
        self.assertEqual(signup_response.status_code, 302)
        new_profile = UserProfile.objects.get(user__username='new-pioneer')
        self.assertTrue(new_profile.is_pioneer)
        self.assertEqual(new_profile.daily_ap, 30)

        parent = Topic.objects.create(
            title='A topic',
            author=verified,
            status='ACTIVE',
        )
        client.force_login(verified.user)
        court_response = client.get(reverse('courtroom'))
        self.assertEqual(court_response.status_code, 200)
        self.assertTemplateUsed(court_response, 'topics/phase_notice.html')
        motion_response = client.post(reverse('submit_motion', args=[parent.pk, 'fallacy']))
        self.assertEqual(motion_response.status_code, 200)
        self.assertTemplateUsed(motion_response, 'topics/phase_notice.html')

        config.phase = 'NORMAL'
        config.save(update_fields=['phase'])
        verified.last_active_date = yesterday
        verified.refresh_ap_if_needed()
        self.assertEqual(verified.daily_ap, 10)
        new_profile.refresh_from_db()
        self.assertTrue(new_profile.is_pioneer)
        profile_response = client.get(reverse('public_profile', args=[new_profile.pk]))
        self.assertContains(profile_response, 'Pioneer')


class OffTopicRelationTrialTests(TestCase):
    def setUp(self):
        SitePhaseConfig.objects.update_or_create(pk=1, defaults={'phase': 'NORMAL'})
        self.parent_author = self.create_profile('parent-author', reputation=50)
        self.creator = self.create_profile(
            'relation-creator',
            reputation=50,
            daily_ap=10,
            verification_status='DEMO_VERIFIED',
        )
        self.parent = Topic.objects.create(
            title='Main topic',
            author=self.parent_author,
            status='ACTIVE',
            upvotes=20,
        )
        self.argument = Topic.objects.create(
            title='Independent argument topic D',
            author=self.creator,
            status='ACTIVE',
            upvotes=5,
        )
        self.relation = Relation.objects.create(
            source=self.argument,
            target=self.parent,
            relation_type='SUPPORT',
            created_by=self.creator,
        )
        self.reporters = [
            self.create_profile(
                f'reporter-{number}',
                reputation=50,
                daily_ap=10,
                verification_status='DEMO_VERIFIED',
            )
            for number in range(5)
        ]
        self.endpoint = reverse('relation_motion', args=[self.relation.pk])

    def create_profile(self, username, **kwargs):
        user = User.objects.create_user(username=username, password='test-password')
        defaults = {'daily_ap': 10, 'verification_status': 'DEMO_VERIFIED'}
        defaults.update(kwargs)
        return UserProfile.objects.create(user=user, display_id=username, **defaults)

    def submit_five_reports_and_appeal(self):
        for reporter in self.reporters:
            client = Client()
            client.force_login(reporter.user)
            response = client.post(self.endpoint, {'reason': 'Off-topic link'})
            self.assertEqual(response.status_code, 302)

        self.relation.refresh_from_db()
        self.assertEqual(self.relation.status, 'FROZEN')
        self.assertEqual(self.relation.off_topic_motions, 5)
        self.creator.refresh_from_db()
        self.assertEqual(self.creator.reputation, 47)
        self.assertTrue(ReputationLog.objects.filter(
            user=self.creator,
            amount=-3,
            topic_id=self.parent.pk,
        ).exists())

        appeal_client = Client()
        appeal_client.force_login(self.creator.user)
        response = appeal_client.post(
            reverse('appeal_relation', args=[self.relation.pk]),
            {'defendant_statement': 'This relation supports the main topic.'},
        )
        self.assertEqual(response.status_code, 302)
        return JuryTrial.objects.get(target_relation=self.relation)

    def assign_one_juror(self, trial):
        juror = self.create_profile('relation-juror', reputation=100)
        trial.required_jurors = 1
        trial.save(update_fields=['required_jurors'])
        CaseAssignment.objects.create(
            assignment_id='phase-two-relation-jury-assignment',
            trial=trial,
            selected_ids_json=json.dumps([juror.pk]),
        )
        return juror

    def test_guilty_verdict_severs_only_relation_and_drops_parent_vote_count(self):
        liker = self.create_profile('argument-liker', reputation=57.5)
        VoteRecord.objects.create(user=liker, topic=self.argument)
        jury_trial = self.submit_five_reports_and_appeal()
        juror = self.assign_one_juror(jury_trial)

        client = Client()
        client.force_login(juror.user)
        response = client.post(
            reverse('jury_vote', args=[jury_trial.pk]),
            {'vote': 'GUILTY', 'comment': 'The relation is off-topic.'},
        )
        self.assertEqual(response.status_code, 302)

        self.relation.refresh_from_db()
        self.parent.refresh_from_db()
        self.argument.refresh_from_db()
        liker.refresh_from_db()
        self.assertEqual(self.relation.status, 'SEVERED')
        self.assertEqual(self.parent.status, 'ACTIVE')
        self.assertEqual(self.argument.status, 'ACTIVE')
        self.assertEqual(self.argument.upvotes, 5)
        self.assertEqual(liker.reputation, 57.5)
        self.assertEqual(
            self.client.get(reverse('topic_detail', args=[self.parent.pk])).context['stats']['support_votes'],
            0,
        )
        self.assertFalse(
            self.client.get(reverse('topic_detail', args=[self.parent.pk])).context['supports']
        )
        self.assertEqual(
            MotionRecord.objects.filter(target_relation=self.relation, motion_type='off_topic').count(),
            5,
        )

    def test_innocent_verdict_restores_relation_and_refunds_creator(self):
        jury_trial = self.submit_five_reports_and_appeal()
        juror = self.assign_one_juror(jury_trial)
        client = Client()
        client.force_login(juror.user)
        response = client.post(
            reverse('jury_vote', args=[jury_trial.pk]),
            {'vote': 'INNOCENT'},
        )
        self.assertEqual(response.status_code, 302)

        self.relation.refresh_from_db()
        self.creator.refresh_from_db()
        self.assertEqual(self.relation.status, 'ACTIVE')
        self.assertEqual(self.relation.off_topic_motions, 0)
        self.assertEqual(self.creator.reputation, 50)
        self.assertEqual(self.creator.daily_ap, 10)
        self.assertFalse(ReputationLog.objects.filter(
            user=self.creator,
            amount=-3,
            topic_id=self.parent.pk,
        ).exists())
        self.assertTrue(all(
            UserProfile.objects.get(pk=reporter.pk).reputation == 45
            for reporter in self.reporters
        ))

        for number in range(5):
            reporter = self.create_profile(
                f'reporter-second-{number}',
                reputation=50,
                daily_ap=10,
            )
            reporter_client = Client()
            reporter_client.force_login(reporter.user)
            reporter_client.post(self.endpoint, {'reason': 'Second review cycle'})

        appeal_client = Client()
        appeal_client.force_login(self.creator.user)
        appeal_client.post(reverse('appeal_relation', args=[self.relation.pk]))
        self.assertEqual(
            JuryTrial.objects.filter(target_relation=self.relation).count(),
            2,
        )
        self.assertEqual(
            JuryTrial.objects.filter(target_relation=self.relation, status='RECRUITING').count(),
            1,
        )
