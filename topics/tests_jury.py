from django.test import TestCase, Client
from django.contrib.auth.models import User
from topics.models import UserProfile, Topic, JuryTrial, select_random_jurors, CaseAssignment, CaseAuditLog, JuryVote

class JuryFlowTest(TestCase):
    def setUp(self):
        # create author
        author_user = User.objects.create_user(username='author', password='pw')
        self.author = UserProfile.objects.create(user=author_user, display_id='Author01', verification_status='DEMO_VERIFIED', reputation=100)
        # create two jurors
        self.juror_users = []
        self.jurors = []
        for i in range(2):
            u = User.objects.create_user(username=f'juror{i}', password='pw')
            p = UserProfile.objects.create(user=u, display_id=f'Juror_{i}', verification_status='DEMO_VERIFIED', reputation=80)
            self.juror_users.append(u)
            self.jurors.append(p)
        # create topic and trial
        self.topic = Topic.objects.create(title='Test case', author=self.author, status='FROZEN', language='zh-hant')
        self.trial = JuryTrial.objects.create(topic=self.topic, status='RECRUITING', required_jurors=2)

    def test_assignment_and_vote_flow(self):
        # run selection
        assignment, selected = select_random_jurors(self.topic, required_jurors=2, min_reputation=60.0)
        self.assertIsNotNone(assignment)
        self.assertEqual(len(selected), 2)
        # ensure CaseAssignment written
        ca = CaseAssignment.objects.filter(trial=self.trial).first()
        self.assertIsNotNone(ca)
        # login as first selected juror and cast vote
        sel_id = selected[0]
        juror_profile = UserProfile.objects.get(id=sel_id)
        client = Client()
        client.force_login(juror_profile.user)
        resp = client.post(f'/court/vote/{self.trial.id}/', {'vote':'INNOCENT', 'comment':'Looks fine'})
        self.assertEqual(resp.status_code, 302)
        # verify vote recorded and audit log created
        self.assertTrue(JuryVote.objects.filter(trial=self.trial, juror=juror_profile).exists())
        self.assertTrue(CaseAuditLog.objects.filter(trial=self.trial, event_type='vote_cast').exists())
