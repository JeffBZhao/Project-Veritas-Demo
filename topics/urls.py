from django.urls import path
from .views import core, court, users

urlpatterns = [
    # 核心頁面
    path('', core.index, name='index'),
    path('search/', core.search, name='search'),
    path('tag/<str:tag_name>/', core.tag_feed, name='tag_feed'),
    path('topic/<int:topic_id>/', core.topic_detail, name='topic_detail'),
    path('topic/create/', core.create_topic, name='create_topic'),
    path('topic/<int:topic_id>/activate/', core.activate_topic, name='activate_topic'),
    path('topic/<int:topic_id>/vote/<str:vote_type>/', core.vote, name='vote'),
    
    # ✅ 法律文件入口
    path('legal/', core.legal_docs, name='legal'),

    # 眾議庭 (Courtroom)
    path('court/', court.court_index, name='courtroom'),
    path('court/vote/<int:trial_id>/<str:verdict>/', court.court_vote, name='court_vote'),

    # 用戶系統
    path('profile/', users.profile, name='profile'),
    path('profile/<str:display_id>/', users.public_profile, name='public_profile'),
    path('notifications/', users.notifications, name='notifications'),
    path('settings/', users.settings_view, name='settings'),
]