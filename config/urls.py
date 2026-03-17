"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from topics.views import users as topic_views

urlpatterns = [
    path('admin/', admin.site.urls),
    
    # Django 內建的語言切換路由
    path('i18n/', include('django.conf.urls.i18n')),
    
    path('accounts/', include('django.contrib.auth.urls')),
    path('accounts/signup/', topic_views.signup, name='signup'),
    
    # 將根目錄交給 topics 應用處理
    path('', include('topics.urls')), 
]