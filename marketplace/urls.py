from django.urls import path
from . import views
from django.contrib.auth import views as auth_views

app_name = 'marketplace'

urlpatterns = [

    # Templates list + details
    path('', views.template_list, name='template_list'),
    path('template/<slug:slug>/', views.template_detail, name='template_detail'),

    # Preview theme (Frontend preview)
    path('preview/<slug:slug>/', views.preview_template, name='preview_template'),
    path('preview-full/<slug:slug>/', views.preview_template_fullscreen, name='preview_template_fullscreen'),

    # User uploaded template file preview (Editor preview)
    path('editor/preview/<int:ut_id>/<path:relpath>/', 
         views.preview_file, name='preview_file'),

    # Template download
    path('template/<int:template_id>/download/', 
         views.download_template, name='download_template'),

    # Upload/edit files
    path('upload/<int:template_id>/', views.upload_template_view, name='upload_template'),
    path('edit/<int:ut_id>/', views.edit_uploaded_template, name='edit_uploaded_template'),
    path('save/<int:ut_id>/', views.save_file_view, name='save_file'),
    path('publish/<int:ut_id>/', views.publish_user_template, name='publish_user_template'),

    # Authentication
     path("login/", views.user_login, name="login"),
     path("register/", views.register, name="register"),
     path("logout/", views.user_logout, name="logout"),

    # path("logout/", 
    #      auth_views.LogoutView.as_view(next_page="/"), 
    #      name="logout"),

    path('create-order/<int:template_id>/', views.create_order, name='create_order'), 
    path('verify-payment/', views.verify_payment, name='verify_payment'),
      path('download/<int:template_id>/', views.download_template, name='download_template'), 
    path('publish/<int:template_id>/', views.publish_template, name='publish_template'),
]


