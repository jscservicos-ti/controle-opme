import os
import re
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'setup.settings')
django.setup()

from django.db import connection
from estoque.models import AuditoriaExclusao, Usuario

print("1. Higienizando logs antigos de exclusão de saídas...")
auditorias_saida = AuditoriaExclusao.objects.filter(tipo_movimento='SAIDA')
corrigidos = 0
for aud in auditorias_saida:
    if 'Paciente:' in aud.identificador:
        match = re.search(r'Atend:\s*(.+)', aud.identificador)
        atendimento = match.group(1).strip() if match else 'N/I'
        aud.identificador = f"Atend: {atendimento}"
        aud.save(update_fields=['identificador'])
        corrigidos += 1
print(f"   -> {corrigidos} registro(s) de auditoria higienizado(s).")

print("2. Verificando códigos de usuários existentes...")
suspeitos = [u.username for u in Usuario.objects.all() if '.' in u.username or ' ' in u.username]
if suspeitos:
    print("   -> ATENÇÃO: Estes logins parecem conter nomes pessoais e devem ser trocados por códigos:")
    for u in suspeitos:
        print(f"      - {u}")
else:
    print("   -> Todos os logins seguem formato sem nome aparente.")

print("3. Compactando SQLite (VACUUM) para zerar fragmentos de colunas antigas no disco...")
if connection.vendor == 'sqlite':
    with connection.cursor() as cursor:
        cursor.execute('VACUUM;')
    print("   -> VACUUM concluído com sucesso.")

print("Higienização LGPD finalizada!")