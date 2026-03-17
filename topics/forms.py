
from django import forms
from django.utils.translation import gettext_lazy as _
from .models import UserProfile, Topic

class ArgumentForm(forms.Form):
    STANCE_CHOICES = [
        ('SUPPORT', _('✅ 支持 (作為正面論據)')),
        ('OPPOSE', _('❌ 反對 (作為反駁論據)')),
        ('EXTENSION', _('🔗 延伸 (開啟新的子議題)'))
    ]
    stance = forms.ChoiceField(choices=STANCE_CHOICES, label=_('立場選擇'))
    content = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': _('請使用完整的陳述句，避免使用「這件事」等指代詞。')}), 
        label=_('您的理由')
    )
    source_url = forms.URLField(required=False, label=_('引用來源 (可選)'))
    
    evidence_level = forms.ChoiceField(
        choices=Topic.EVIDENCE_CHOICES, 
        required=False, 
        initial=0, 
        label=_('證據質量評級')
    )

class ProfileSettingsForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ['display_id']
        labels = {
            'display_id': _('匿名顯示ID')
        }
        help_texts = {
            'display_id': _('這是其他用戶在社區中看到您的名字。建議使用匿名化代號。')
        }