import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from topics.ai_utils import build_argument_graph
from topics.models import (
    CaseAssignment,
    JuryTrial,
    JuryVote,
    MotionRecord,
    Topic,
    UserProfile,
    get_eligible_jurors,
    get_jury_threshold,
)


class MotionSubmissionFixTests(TestCase):
    def setUp(self):
        self.author = self.create_profile('motion_author', reputation=70)
        self.juror = self.create_profile('motion_juror', reputation=70)
        self.topic = Topic.objects.create(
            title='A motion test topic',
            author=self.author,
            status='ACTIVE',
        )
        self.client = Client()
        self.client.force_login(self.juror.user)

    def create_profile(self, username, reputation):
        user = User.objects.create_user(username=username)
        return UserProfile.objects.create(
            user=user,
            display_id=username,
            reputation=reputation,
            verification_status='DEMO_VERIFIED',
            daily_ap=10,
        )

    def test_motion_route_is_registered_and_valid_motion_is_recorded(self):
        response = self.client.post(
            reverse(
                'submit_motion',
                kwargs={'topic_id': self.topic.id, 'motion_type': 'fallacy'},
            ),
            {'reason': 'A test reason'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            MotionRecord.objects.filter(
                user=self.juror,
                topic=self.topic,
                motion_type='fallacy',
            ).exists()
        )
        self.juror.refresh_from_db()
        self.assertEqual(self.juror.daily_ap, 8)

    def test_invalid_motion_type_has_no_ap_or_record_side_effect(self):
        response = self.client.post(
            f'/court/topic/{self.topic.id}/motion/not-a-motion/',
            {'reason': 'Should be rejected'},
        )

        self.assertEqual(response.status_code, 302)
        self.juror.refresh_from_db()
        self.assertEqual(self.juror.daily_ap, 10)
        self.assertFalse(MotionRecord.objects.exists())

    def test_author_cannot_submit_motion_against_own_topic(self):
        self.client.force_login(self.author.user)

        response = self.client.post(
            reverse(
                'submit_motion',
                kwargs={'topic_id': self.topic.id, 'motion_type': 'fallacy'},
            ),
            {'reason': 'Self-report'},
        )

        self.assertEqual(response.status_code, 302)
        self.author.refresh_from_db()
        self.assertEqual(self.author.daily_ap, 10)
        self.assertFalse(MotionRecord.objects.exists())


class AccountAndQuotaFixTests(TestCase):
    def create_profile(self, username, **profile_fields):
        user = User.objects.create_user(username=username)
        return UserProfile.objects.create(
            user=user,
            display_id=username,
            **profile_fields,
        )

    def test_demo_verification_cannot_be_repeated_to_restore_reputation_or_ap(self):
        profile = self.create_profile(
            'already_verified',
            verification_status='DEMO_VERIFIED',
            reputation=39.9,
            daily_ap=1,
            last_active_date=timezone.now().date(),
        )
        client = Client()
        client.force_login(profile.user)

        response = client.post(
            reverse('demo_verify'),
            {'agree_demo_terms': 'on'},
        )

        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.reputation, 39.9)
        self.assertEqual(profile.daily_ap, 1)

    def test_daily_ai_quota_resets_with_ap_refresh(self):
        profile = self.create_profile(
            'ai_quota_user',
            verification_status='DEMO_VERIFIED',
            reputation=60,
            daily_ap=0,
            daily_ai_count=10,
            last_active_date=timezone.now().date() - timedelta(days=1),
        )

        profile.refresh_ap_if_needed()

        profile.refresh_from_db()
        self.assertEqual(profile.daily_ai_count, 0)
        self.assertEqual(profile.last_active_date, timezone.now().date())

    def test_create_and_detail_pages_receive_remaining_ai_quota(self):
        profile = self.create_profile(
            'quota_context_user',
            verification_status='DEMO_VERIFIED',
            reputation=70,
            daily_ap=10,
            daily_ai_count=4,
        )
        topic = Topic.objects.create(
            title='Quota context topic',
            author=profile,
            status='ACTIVE',
        )
        client = Client()
        client.force_login(profile.user)

        create_response = client.get(reverse('create_topic'))
        detail_response = client.get(
            reverse('topic_detail', kwargs={'topic_id': topic.id})
        )

        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(create_response.context['remaining_ai_quota'], 6)
        self.assertEqual(detail_response.context['remaining_ai_quota'], 6)
        self.assertContains(create_response, '6 / 10')
        self.assertContains(detail_response, '6 / 10')


class JuryEligibilityAndVoteFixTests(TestCase):
    def create_profile(self, username, reputation, verified=True):
        user = User.objects.create_user(username=username)
        return UserProfile.objects.create(
            user=user,
            display_id=username,
            reputation=reputation,
            verification_status='DEMO_VERIFIED' if verified else 'UNVERIFIED',
            daily_ap=10,
        )

    def create_trial(self, topic, status='RECRUITING'):
        return JuryTrial.objects.create(
            topic=topic,
            status=status,
            required_jurors=7,
        )

    def assign(self, trial, juror):
        return CaseAssignment.objects.create(
            assignment_id=f'assignment-{trial.id}',
            trial=trial,
            selected_ids_json=json.dumps([juror.id]),
        )

    def test_dynamic_threshold_is_shared_by_page_and_candidate_pool(self):
        author = self.create_profile('threshold_author', 40)
        juror = self.create_profile('threshold_juror', 55.5)
        topic = Topic.objects.create(title='Threshold topic', author=author)

        self.assertEqual(get_jury_threshold(), 55.5)
        self.assertIn(juror, get_eligible_jurors(topic))

        client = Client()
        client.force_login(juror.user)
        response = client.get(reverse('courtroom'))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['can_judge'])

    def test_unverified_user_is_not_marked_eligible_on_court_page(self):
        unverified = self.create_profile('unverified_high_score', 90, verified=False)
        client = Client()
        client.force_login(unverified.user)

        response = client.get(reverse('courtroom'))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['can_judge'])
        self.assertFalse(response.context['can_judge_today'])

    def test_concluded_trial_rejects_vote_without_settling_again(self):
        juror = self.create_profile('concluded_trial_juror', 80)
        author = self.create_profile('concluded_trial_author', 40)
        topic = Topic.objects.create(
            title='Concluded topic',
            author=author,
            status='FROZEN',
        )
        trial = self.create_trial(topic, status='CONCLUDED')
        self.assign(trial, juror)
        client = Client()
        client.force_login(juror.user)

        response = client.post(
            reverse('jury_vote', kwargs={'trial_id': trial.id}),
            {'vote': 'INNOCENT'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(JuryVote.objects.filter(trial=trial).exists())
        trial.refresh_from_db()
        juror.refresh_from_db()
        self.assertEqual(trial.status, 'CONCLUDED')
        self.assertEqual(trial.verdict, 'PENDING')
        self.assertEqual(juror.daily_ap, 10)

    def test_jury_vote_endpoint_rechecks_daily_limit(self):
        juror = self.create_profile('daily_limit_juror', 80)
        author = self.create_profile('daily_limit_author', 40)
        current_topic = Topic.objects.create(
            title='Current topic',
            author=author,
            status='FROZEN',
        )
        current_trial = self.create_trial(current_topic)
        self.assign(current_trial, juror)

        for index in range(3):
            topic = Topic.objects.create(
                title=f'Prior topic {index}',
                author=author,
                status='FROZEN',
            )
            trial = self.create_trial(topic)
            JuryVote.objects.create(
                trial=trial,
                juror=juror,
                vote='INNOCENT',
            )

        client = Client()
        client.force_login(juror.user)
        response = client.post(
            reverse('jury_vote', kwargs={'trial_id': current_trial.id}),
            {'vote': 'INNOCENT'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(JuryVote.objects.filter(juror=juror).count(), 3)
        juror.refresh_from_db()
        self.assertEqual(juror.daily_ap, 10)

    def test_court_page_passes_clamped_remaining_hearings(self):
        juror = self.create_profile('remaining_hearings_juror', 70)
        author = self.create_profile('remaining_hearings_author', 40)
        for index in range(4):
            topic = Topic.objects.create(
                title=f'Already voted topic {index}',
                author=author,
                status='FROZEN',
            )
            trial = self.create_trial(topic)
            if index < 3:
                JuryVote.objects.create(
                    trial=trial,
                    juror=juror,
                    vote='INNOCENT',
                )

        client = Client()
        client.force_login(juror.user)
        response = client.get(reverse('courtroom'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['remaining_hearings'], 0)
        self.assertContains(response, '0 / 3')


class ArgumentGraphNormalizationFixTests(TestCase):
    def test_leaf_status_is_preserved_and_sibling_gate_updates_parent(self):
        graph = {
            'nodes': [
                {
                    'id': 'root',
                    'parent_id': None,
                    'relation_type': 'NONE',
                    'node_status': 'UNKNOWN',
                },
                {
                    'id': 'premise-a',
                    'parent_id': 'root',
                    'relation_type': 'AND',
                    'group_id': 'root-and',
                    'node_status': 'FALSE',
                },
                {
                    'id': 'premise-b',
                    'parent_id': 'root',
                    'relation_type': 'AND',
                    'group_id': 'root-and',
                    'node_status': 'TRUE',
                },
            ]
        }

        normalized = build_argument_graph(graph)
        nodes = {node['id']: node for node in normalized['nodes']}

        self.assertEqual(nodes['premise-a']['node_status'], 'FALSE')
        self.assertEqual(nodes['premise-b']['node_status'], 'TRUE')
        self.assertEqual(nodes['root']['node_status'], 'FALSE')

    def test_missing_parent_is_removed_and_cycle_is_broken(self):
        graph = build_argument_graph({
            'nodes': [
                {'id': 'A', 'parent_id': 'B', 'relation_type': 'AND'},
                {'id': 'B', 'parent_id': 'A', 'relation_type': 'OR'},
                {'id': 'orphan', 'parent_id': 'missing', 'relation_type': 'AND'},
            ]
        })
        nodes = {node['id']: node for node in graph['nodes']}

        self.assertIsNone(nodes['orphan']['parent_id'])
        for node in nodes.values():
            parent_id = node['parent_id']
            self.assertTrue(parent_id is None or parent_id in nodes)

        for start_id in nodes:
            visited = set()
            current_id = start_id
            while current_id is not None:
                self.assertNotIn(current_id, visited)
                visited.add(current_id)
                current_id = nodes[current_id]['parent_id']
