from django.urls import path
from .views import core, court, users
from django.contrib import admin

urlpatterns = [
    # 核心話題流
    path('', core.index, name='index'),
    path('topic/<int:topic_id>/', core.topic_detail, name='topic_detail'),
    path('topic/<int:topic_id>/vote/<str:vote_type>/', core.vote, name='topic_vote'),
    path('topic/create/', core.create_topic, name='create_topic'),
    path('topic/<int:topic_id>/activate/', core.activate_topic, name='topic_activate'),
    
    # ✅ 新增標籤頁路由
    path('tag/<str:tag_name>/', core.tag_feed, name='tag_feed'),
    
    # 搜索
    path('search/', core.search, name='search'),

    # ✅ 新增合規文檔路由
    path('legal/', core.legal_docs, name='legal'),
    
    # 法庭機制
    path('court/', court.court_index, name='courtroom'),
    path('court/assign/', court.court_assign, name='court_assign'),
    path('trial/<int:trial_id>/vote/', court.jury_vote, name='jury_vote'),
    path('topic/<int:topic_id>/motion/<str:motion_type>/', court.submit_motion, name='topic_motion'),
    path('topic/<int:topic_id>/appeal/', court.appeal_topic, name='topic_appeal'),
    # ✅ 新增：公眾評價判例
    path('court/trial/<int:trial_id>/review/<str:review_type>/', court.review_trial, name='review_trial'),
    
    # 用戶與基礎模塊
    path('accounts/signup/', users.signup, name='signup'),
    path('profile/', users.profile, name='profile'),
    path('profile/settings/', users.profile_settings, name='profile_settings'),
    path('citizen/<int:profile_id>/', users.public_profile, name='public_profile'),
    path('notifications/', users.notifications, name='notifications'),

]