from django.urls import path
from .views import core, court, users, analysis

urlpatterns = [
    # 核心頁面
    path('', core.index, name='index'),
    path('search/', core.search, name='search'),
    path('tag/<str:tag_name>/', core.tag_feed, name='tag_feed'),
    path('topic/<int:topic_id>/', core.topic_detail, name='topic_detail'),
    path('topic/create/', core.create_topic, name='create_topic'),
    path('topic/<int:topic_id>/activate/', core.activate_topic, name='topic_activate'),
    path('topic/<int:topic_id>/activate/', core.activate_topic, name='activate_topic'),
    path('topic/<int:topic_id>/vote/<str:vote_type>/', core.vote, name='topic_vote'),
    path('topic/<int:topic_id>/vote/<str:vote_type>/', core.vote, name='vote'),
    path('topic/<int:topic_id>/appeal/', court.appeal_topic, name='topic_appeal'),
    
    # ✅ 法律文件入口
    path('legal/', core.legal_docs, name='legal'),

    # 眾議庭 (Courtroom)
    path('court/', court.court_index, name='courtroom'),
    path('court/topic/<int:topic_id>/motion/<str:motion_type>/', court.submit_motion, name='submit_motion'),
    path('court/relation/<int:relation_id>/motion/off_topic/', court.submit_relation_motion, name='relation_motion'),
    path('court/relation/<int:relation_id>/appeal/', court.appeal_relation, name='appeal_relation'),
    path('court/assign/', court.court_assign, name='court_assign'),
    path('court/review/<int:trial_id>/<str:review_type>/', court.review_trial, name='review_trial'),
    path('court/vote/<int:trial_id>/', court.jury_vote, name='jury_vote'),

    # 用戶系統
    path('profile/', users.profile, name='profile'),
    path('profile/<str:display_id>/', users.public_profile, name='public_profile'),
    path('notifications/', users.notifications, name='notifications'),
    path('settings/', users.profile_settings, name='profile_settings'),
    path('settings/demo-verify/', users.verify_demo_account, name='demo_verify'),
    path('settings/legacy/', users.profile_settings, name='settings'),
    path('auth/openrouter/callback/', users.openrouter_callback, name='openrouter_callback'),

    # 論證樹 / 邏輯解剖
    path('logic-lab/', analysis.logic_lab, name='logic_lab'),
    path('logic-lab/new/', analysis.logic_lab_form, name='logic_lab_form'),
    path('logic-lab/api/', analysis.logic_lab_api, name='logic_lab_api'),
    path('logic-lab/<uuid:analysis_id>/', analysis.logic_lab_detail, name='logic_lab_detail'),
    path('logic-lab/<uuid:analysis_id>/public/', analysis.logic_lab_make_public, name='logic_lab_make_public'),
]