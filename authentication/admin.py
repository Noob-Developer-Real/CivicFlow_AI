from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from authentication.models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
	list_display = ("username", "email", "role", "department", "is_active", "is_staff")
	list_filter = ("role", "department", "is_active", "is_staff", "is_verified_activist")
	search_fields = ("username", "email", "first_name", "last_name")
	fieldsets = DjangoUserAdmin.fieldsets + (
		("Civic Flow", {"fields": ("role", "department", "is_verified_activist")}),
	)
	def save_model(self, request, obj, form, change):
		if obj.role == User.Role.ACTIVIST:
			obj.is_verified_activist = True
		elif obj.role in (User.Role.CITIZEN, User.Role.OFFICER):
			obj.is_verified_activist = False
		super().save_model(request, obj, form, change)

	add_fieldsets = DjangoUserAdmin.add_fieldsets + (
		("Civic Flow", {"fields": ("email", "role", "department", "is_verified_activist")}),
	)
