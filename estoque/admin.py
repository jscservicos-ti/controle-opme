from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Usuario, Especie, Fornecedor, Produto, Entrada, Saida, Baixa, MotivoBaixa

class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'is_ti', 'is_staff', 'is_active')
    search_fields = ('username',)
    ordering = ('username',)
    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        (
            'Permissões do Sistema OPME',
            {
                'fields': (
                    'is_ti',
                    'primeiro_acesso',
                    'empresas',
                ),
            },
        ),
        (
            'Permissões Django',
            {
                'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions'),
            },
        ),
        ('Datas Importantes', {'fields': ('last_login', 'date_joined')}),
    )

admin.site.register(Usuario, CustomUserAdmin)
admin.site.register(Especie)
admin.site.register(Fornecedor)
admin.site.register(Produto)
admin.site.register(Entrada)
admin.site.register(Saida)
admin.site.register(Baixa)
admin.site.register(MotivoBaixa)