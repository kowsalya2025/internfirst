from django.contrib import admin
from .models import Template, Purchase, UserTemplate

@admin.register(Template)
class TemplateAdmin(admin.ModelAdmin):
    list_display = ('name','slug','price','folder_name')
    prepopulated_fields = {"slug": ("name",)}

@admin.register(Purchase)
class PurchaseAdmin(admin.ModelAdmin):
    list_display = ('user','template','paid','purchased_at')

@admin.register(UserTemplate)
class UserTemplateAdmin(admin.ModelAdmin):
    list_display = ('user','template','updated_at')



