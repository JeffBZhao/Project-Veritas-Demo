from django.contrib import admin
from .models import (
	UserProfile, SitePhaseConfig, Topic, Relation, VoteRecord, MotionRecord,
	JuryTrial, JuryVote, Notification, ReputationLog, TrialReview,
	JurorEligibility, CaseAssignment, CaseAuditLog, CaseChallenge, CaseReviewTrigger
)
from django.contrib import admin
import json
from django.http import HttpResponse


class CaseAuditLogAdmin(admin.ModelAdmin):
	list_display = ('trial', 'event_type', 'created_at')
	search_fields = ('event_type', 'payload', 'event_hash')
	actions = ['export_as_json']

	def export_as_json(self, request, queryset):
		data = []
		for obj in queryset:
			data.append({
				'trial_id': obj.trial_id,
				'event_type': obj.event_type,
				'payload': obj.payload,
				'event_hash': obj.event_hash,
				'created_at': obj.created_at.isoformat(),
			})
		resp = HttpResponse(json.dumps(data, ensure_ascii=False, indent=2), content_type='application/json')
		resp['Content-Disposition'] = 'attachment; filename=audit_logs.json'
		return resp
	export_as_json.short_description = 'Export selected audit logs as JSON'


admin.site.register(UserProfile)
admin.site.register(SitePhaseConfig)
admin.site.register(Topic)
admin.site.register(Relation)
admin.site.register(VoteRecord)
admin.site.register(MotionRecord)
admin.site.register(JuryTrial)
admin.site.register(JuryVote)
admin.site.register(Notification)
admin.site.register(ReputationLog)
admin.site.register(TrialReview)
admin.site.register(JurorEligibility)
admin.site.register(CaseAssignment)
admin.site.register(CaseChallenge)
admin.site.register(CaseReviewTrigger)
admin.site.register(CaseAuditLog, CaseAuditLogAdmin)