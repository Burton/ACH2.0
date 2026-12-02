from django.contrib import admin

from .models import Comment, Credibility, Evidence, FirstPass, Hypothesis, JoinRequest, Membership, Project, Rating


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ["title", "owner", "public", "open_membership", "created"]
    search_fields = ["title", "description", "keywords"]
    inlines = [MembershipInline]


@admin.register(Hypothesis)
class HypothesisAdmin(admin.ModelAdmin):
    list_display = ["label", "project", "created"]
    search_fields = ["label"]


@admin.register(Evidence)
class EvidenceAdmin(admin.ModelAdmin):
    list_display = ["name", "project", "number", "type", "serial_number"]
    search_fields = ["name", "serial_number", "code"]


admin.site.register([Rating, Credibility, Comment, JoinRequest, FirstPass])
