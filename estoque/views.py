import io
import os
import json
import zipfile
import tempfile
from pathlib import Path
from datetime import date, datetime
from functools import wraps

import openpyxl
from django.conf import settings
from django.core.management import call_command
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.db.models import ProtectedError, Sum, Q
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib.auth import update_session_auth_hash
from django.utils.timezone import make_aware
from django.utils import timezone

from .models import (
    Produto, Especie, Fornecedor, Entrada, ItemEntrada, MotivoBaixa,
    Saida, ItemSaida, Baixa, ItemBaixa, Usuario, HistoricoEntrada,
    HistoricoSaida, HistoricoBaixa, AuditoriaExclusao, ItemAuditoriaExclusao,
    Empresa, Estoque, Defeito, Especialidade, Manutencao, Marca,
    LocalEstoque, Transferencia, ItemTransferencia, HistoricoTransferencia
)

from .forms import (
    ProdutoForm, EspecieForm, FornecedorForm, EntradaForm, ItemEntradaFormSet,
    MotivoBaixaForm, SaidaForm, ItemSaidaFormSet, BaixaForm, ItemBaixaFormSet,
    UsuarioForm, MudarSenhaForm, EmpresaForm, DefeitoForm, EspecialidadeForm,
    ManutencaoEnvioForm, ManutencaoConclusaoForm, MarcaForm,
    TransferenciaForm, ItemTransferenciaFormSet, LocalEstoqueForm
)


def ti_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if not (getattr(request.user, 'is_ti', False) or getattr(request.user, 'is_superuser', False)):
            messages.error(request, 'ACESSO BLOQUEADO: Você não tem permissão para realizar esta ação.')
            return redirect('index')
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def gerar_detalhes_edicao(form, formset):
    detalhes = []
    if form.has_changed():
        for field in form.changed_data:
            detalhes.append(f"Capa [{field.upper()}] alterada")
    for f in formset.forms:
        if not f.cleaned_data:
            continue
        is_delete = f.cleaned_data.get('DELETE', False)
        if is_delete:
            prod_id, qtd = f.initial.get('produto'), f.initial.get('quantidade')
            if prod_id:
                try:
                    detalhes.append(f"Removido: {Produto.objects.get(pk=prod_id).nome} (Qtd: {qtd})")
                except Exception:
                    pass
            continue
        produto = f.cleaned_data.get('produto')
        if not produto:
            continue
        if f in formset.extra_forms and f.has_changed():
            detalhes.append(f"Adicionado: {produto.nome} (Qtd: {f.cleaned_data.get('quantidade')})")
        elif f in formset.initial_forms and f.has_changed():
            mudancas = []
            if 'quantidade' in f.changed_data:
                mudancas.append(f"Qtd de {f.initial.get('quantidade', 0)} para {f.cleaned_data.get('quantidade', 0)}")
            if 'lote' in f.changed_data:
                mudancas.append(f"Lote de '{f.initial.get('lote') or 'Vazio'}' para '{f.cleaned_data.get('lote') or 'Vazio'}'")
            if mudancas:
                detalhes.append(f"{produto.nome} -> {', '.join(mudancas)}")
    return " | ".join(detalhes) if detalhes else "Edição salva sem mudanças nos dados."


# --- SELEÇÃO DE EMPRESA ---
@login_required
def selecionar_empresa(request):
    is_ti_ou_admin = getattr(request.user, 'is_ti', False) or getattr(request.user, 'is_superuser', False)
    empresas = request.user.empresas.filter(ativo=True)
    if not empresas.exists() and not is_ti_ou_admin:
        return render(request, 'estoque/erro_permissao.html', {'msg': 'Seu usuário não possui vínculo com nenhuma empresa ativa. Contate o TI.'})
    if request.method == 'POST':
        empresa_id = request.POST.get('empresa_id')
        if empresa_id:
            empresa = get_object_or_404(Empresa, id=empresa_id)
            if is_ti_ou_admin or empresa in empresas:
                request.session['empresa_id'] = empresa.id
                request.session['empresa_nome'] = empresa.nome
                messages.success(request, f'Bem-vindo(a) ao sistema da empresa {empresa.nome}!')
                return redirect('index')
    if is_ti_ou_admin:
        empresas = Empresa.objects.filter(ativo=True)
    return render(request, 'estoque/selecionar_empresa.html', {'empresas': empresas})


# --- EMPRESAS (Apenas TI) ---
@ti_required
def empresa_list(request):
    return render(request, 'estoque/empresa_list.html', {'empresas': Empresa.objects.all()})


@ti_required
def empresa_form_view(request, id=None):
    empresa = get_object_or_404(Empresa, id=id) if id else None
    if request.method == 'POST':
        form = EmpresaForm(request.POST, instance=empresa)
        if form.is_valid():
            form.save()
            messages.success(request, 'Empresa salva com sucesso!')
            return redirect('empresa_list')
    else:
        form = EmpresaForm(instance=empresa)
    return render(request, 'estoque/empresa_form.html', {'form': form, 'empresa': empresa})


# --- USUÁRIOS E SENHAS ---
@login_required
def mudar_senha(request):
    if request.method == 'POST':
        form = MudarSenhaForm(request.POST)
        if form.is_valid():
            user = request.user
            user.set_password(form.cleaned_data['nova_senha'])
            user.primeiro_acesso = False
            user.save()
            update_session_auth_hash(request, user)
            return redirect('selecionar_empresa')
    else:
        form = MudarSenhaForm()
    return render(request, 'estoque/mudar_senha.html', {'form': form})


@ti_required
def usuario_list(request):
    return render(request, 'estoque/usuario_list.html', {'usuarios': Usuario.objects.all().order_by('username')})


@ti_required
def usuario_form_view(request, id=None):
    usuario = get_object_or_404(Usuario, id=id) if id else None
    if request.method == 'POST':
        form = UsuarioForm(request.POST, instance=usuario)
        if form.is_valid():
            user = form.save(commit=False)
            if not id:
                user.set_password(user.username)
                user.primeiro_acesso = True
            user.save()
            form.save_m2m()
            messages.success(request, 'Usuário salvo com sucesso!')
            return redirect('usuario_list')
    else:
        form = UsuarioForm(instance=usuario)
    return render(request, 'estoque/usuario_form.html', {'form': form, 'usuario': usuario})


@ti_required
def usuario_reset_senha(request, id):
    user = get_object_or_404(Usuario, id=id)
    if request.method == 'POST':
        user.set_password(user.username)
        user.primeiro_acesso = True
        user.save()
        messages.success(request, 'Senha resetada.')
        return redirect('usuario_list')
    return render(request, 'estoque/confirmar_exclusao.html', {'item': f'o RESET de senha do usuário {user.username}', 'url_cancelar': 'usuario_list'})


# --- DASHBOARD ---
@login_required
def index(request):
    empresa_id = request.session.get('empresa_id')

    zerados = Produto.objects.filter(ativo=True).exclude(
        estoques__empresa_id=empresa_id,
        estoques__quantidade__gt=0
    ).count()

    total_pecas_estoque = Estoque.objects.filter(
        empresa_id=empresa_id
    ).aggregate(total=Sum('quantidade'))['total'] or 0

    itens_em_manutencao = Manutencao.objects.filter(
        empresa_id=empresa_id, status='PENDENTE'
    ).aggregate(total=Sum('quantidade'))['total'] or 0

    context = {
        'total_produtos': total_pecas_estoque,
        'produtos_zerados': zerados,
        'total_fornecedores': Fornecedor.objects.filter(ativo=True).count(),
        'itens_em_manutencao': itens_em_manutencao,

        'ultimas_entradas': Entrada.objects.filter(empresa_id=empresa_id).order_by('-data_entrada')[:5],
        'ultimas_saidas': Saida.objects.filter(empresa_id=empresa_id).order_by('-data_saida')[:5],
        'ultimas_baixas': Baixa.objects.filter(empresa_id=empresa_id).order_by('-data_baixa')[:5],
        'ultimas_manutencoes': Manutencao.objects.filter(empresa_id=empresa_id).order_by('-data_registro')[:5],
    }
    return render(request, 'estoque/index.html', context)


@ti_required
def auditoria_list(request):
    empresa_id = request.session.get('empresa_id')
    auditorias = AuditoriaExclusao.objects.filter(empresa_id=empresa_id).order_by('-data_exclusao')
    return render(request, 'estoque/auditoria_list.html', {'auditorias': auditorias})


@ti_required
def auditoria_detail(request, id):
    return render(request, 'estoque/auditoria_detail.html', {'auditoria': get_object_or_404(AuditoriaExclusao, id=id, empresa_id=request.session.get('empresa_id'))})


# --- PRODUTOS ---
@login_required
def produto_list(request):
    empresa_id = request.session.get('empresa_id')
    produtos = Produto.objects.all()
    q = request.GET.get('q', '')

    if q:
        if q.isdigit():
            produtos = produtos.filter(Q(id=q) | Q(nome__icontains=q))
        else:
            produtos = produtos.filter(nome__icontains=q)

    status = request.GET.get('status', '')
    if status == 'ativo':
        produtos = produtos.filter(ativo=True)
    elif status == 'inativo':
        produtos = produtos.filter(ativo=False)

    especie_id = request.GET.get('especie', '')
    if especie_id:
        produtos = produtos.filter(especie_id=especie_id)

    estoque_filtro = request.GET.get('estoque_filtro', '')
    if estoque_filtro == 'com_estoque':
        produtos = produtos.filter(estoques__empresa_id=empresa_id, estoques__quantidade__gt=0)
    elif estoque_filtro == 'zerados':
        produtos = produtos.exclude(estoques__empresa_id=empresa_id, estoques__quantidade__gt=0)

    sort = request.GET.get('sort', 'id')
    if sort in ['id', '-id', 'nome', '-nome']:
        produtos = produtos.order_by(sort)

    for p in produtos:
        total_estoque = Estoque.objects.filter(produto=p, empresa_id=empresa_id).aggregate(t=Sum('quantidade'))['t'] or 0
        p.saldo_empresa = total_estoque

    locais_ativos = LocalEstoque.objects.filter(empresa_id=empresa_id, ativo=True)

    context = {
        'produtos': produtos,
        'especies': Especie.objects.all(),
        'locais': locais_ativos,
        'q': q,
        'status': status,
        'especie_id': especie_id,
        'estoque_filtro': estoque_filtro,
        'sort': sort
    }
    return render(request, 'estoque/produto_list.html', context)


@login_required
def produto_export(request):
    empresa_id = request.session.get('empresa_id')
    tipo = request.GET.get('tipo', 'sintetica')
    formato = request.GET.get('formato', 'excel')
    produtos = Produto.objects.all().order_by('nome')
    locais_selecionados = request.GET.getlist('locais')

    for p in produtos:
        total_estoque = Estoque.objects.filter(
            produto=p,
            empresa_id=empresa_id,
            local_id__in=locais_selecionados
        ).aggregate(t=Sum('quantidade'))['t'] or 0
        p.saldo_empresa = total_estoque

    if tipo == 'sintetica' and request.GET.get('zerados', '0') == '0':
        produtos = [p for p in produtos if p.saldo_empresa > 0]

    dados_analiticos = []
    if tipo == 'analitica':
        for p in produtos:
            entradas = ItemEntrada.objects.filter(produto=p, entrada__empresa_id=empresa_id).values('lote', 'validade').annotate(total_in=Sum('quantidade'))
            lotes_produto = []
            for e in entradas:
                lote = e['lote']
                saidas = ItemSaida.objects.filter(produto=p, lote=lote, saida__empresa_id=empresa_id).aggregate(t=Sum('quantidade'))['t'] or 0
                baixas = ItemBaixa.objects.filter(produto=p, lote=lote, baixa__empresa_id=empresa_id).aggregate(t=Sum('quantidade'))['t'] or 0
                saldo = e['total_in'] - saidas - baixas
                if saldo > 0:
                    lotes_produto.append({'lote': lote or 'Sem Lote', 'validade': e['validade'], 'saldo': saldo})
            if lotes_produto:
                dados_analiticos.append({'produto': p, 'lotes': lotes_produto})

    if formato == 'excel':
        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename=estoque_{tipo}.xlsx'
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "OPME"
        if tipo == 'sintetica':
            ws.append(['Código', 'Nome do Produto', 'Espécie', 'Status', 'Estoque Empresa Atual'])
            for p in produtos:
                ws.append([p.id, p.nome, p.especie.nome, 'Ativo' if p.ativo else 'Inativo', p.saldo_empresa])
        else:
            ws.append(['Código', 'Nome do Produto', 'Espécie', 'Lote', 'Validade', 'Quantidade Disponível'])
            for item in dados_analiticos:
                for l in item['lotes']:
                    val = l['validade'].strftime('%d/%m/%Y') if l['validade'] else '-'
                    ws.append([item['produto'].id, item['produto'].nome, item['produto'].especie.nome, l['lote'], val, l['saldo']])
        wb.save(response)
        return response

    return render(request, 'estoque/relatorio_imprimir.html', {'tipo': tipo, 'produtos': produtos, 'dados_analiticos': dados_analiticos})


@login_required
def produto_detail(request, id):
    empresa_id = request.session.get('empresa_id')
    produto = get_object_or_404(Produto, id=id)

    saldos_locais = Estoque.objects.filter(produto=produto, empresa_id=empresa_id, quantidade__gt=0)
    saldo_total = saldos_locais.aggregate(t=Sum('quantidade'))['t'] or 0

    lotes_info = []

    if produto.controla_lote:
        entradas = ItemEntrada.objects.filter(produto=produto, entrada__empresa_id=empresa_id)
        saidas = ItemSaida.objects.filter(produto=produto, saida__empresa_id=empresa_id)
        baixas = ItemBaixa.objects.filter(produto=produto, baixa__empresa_id=empresa_id)
        transf_in = ItemTransferencia.objects.filter(produto=produto, transferencia__empresa_id=empresa_id)
        transf_out = ItemTransferencia.objects.filter(produto=produto, transferencia__empresa_id=empresa_id)
        manuts = Manutencao.objects.filter(produto=produto, empresa_id=empresa_id, status__in=['PENDENTE', 'DESCARTADO'])

        lotes_unicos = set(entradas.values_list('lote', flat=True)) | set(transf_in.values_list('lote', flat=True))
        locais = LocalEstoque.objects.filter(empresa_id=empresa_id)

        for lote in lotes_unicos:
            if not lote:
                continue

            e_g = entradas.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            s_g = saidas.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            b_g = baixas.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            ti_g = transf_in.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            to_g = transf_out.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            m_g = manuts.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0

            saldo_lote_global = (e_g + ti_g) - (s_g + b_g + to_g + m_g)

            if saldo_lote_global > 0:
                detalhe_locais = []
                saldo_mapeado = 0

                for local in locais:
                    e = entradas.filter(lote=lote, entrada__local=local).aggregate(t=Sum('quantidade'))['t'] or 0
                    s = saidas.filter(lote=lote, saida__local=local).aggregate(t=Sum('quantidade'))['t'] or 0
                    b = baixas.filter(lote=lote, baixa__local=local).aggregate(t=Sum('quantidade'))['t'] or 0
                    ti = transf_in.filter(lote=lote, transferencia__local_destino=local).aggregate(t=Sum('quantidade'))['t'] or 0
                    to = transf_out.filter(lote=lote, transferencia__local_origem=local).aggregate(t=Sum('quantidade'))['t'] or 0
                    m = manuts.filter(lote=lote, local=local).aggregate(t=Sum('quantidade'))['t'] or 0

                    saldo_local = (e + ti) - (s + b + to + m)

                    if saldo_local > 0:
                        detalhe_locais.append({'nome': local.nome, 'saldo': saldo_local})
                        saldo_mapeado += saldo_local

                saldo_perdido = saldo_lote_global - saldo_mapeado
                if saldo_perdido > 0:
                    detalhe_locais.append({
                        'nome': 'Local Não Especificado (Legado)',
                        'saldo': saldo_perdido
                    })

                validade = entradas.filter(lote=lote).exclude(validade__isnull=True).values_list('validade', flat=True).first()

                lotes_info.append({
                    'lote': lote,
                    'validade': validade,
                    'saldo_total': saldo_lote_global,
                    'locais': detalhe_locais
                })

    context = {
        'produto': produto,
        'saldo_total': saldo_total,
        'saldos_locais': saldos_locais,
        'lotes_info': lotes_info
    }
    return render(request, 'estoque/produto_detail.html', context)


@ti_required
def produto_form_view(request, id=None):
    produto = get_object_or_404(Produto, id=id) if id else None
    if request.method == 'POST':
        form = ProdutoForm(request.POST, instance=produto)
        if form.is_valid():
            form.save()
            return redirect('produto_list')
    else:
        form = ProdutoForm(instance=produto)
    return render(request, 'estoque/produto_form.html', {'form': form})


@ti_required
def produto_delete(request, id):
    produto = get_object_or_404(Produto, id=id)
    if request.method == 'POST':
        try:
            produto.delete()
        except ProtectedError:
            pass
        return redirect('produto_list')
    return render(request, 'estoque/confirmar_exclusao.html', {'item': produto.nome, 'url_cancelar': 'produto_list'})


# --- CADASTROS GLOBAIS ---
@ti_required
def local_estoque_list(request):
    empresa_id = request.session.get('empresa_id')
    locais = LocalEstoque.objects.filter(empresa_id=empresa_id).order_by('-tipo', 'nome')
    return render(request, 'estoque/local_estoque_list.html', {'locais': locais})


@ti_required
def local_estoque_form_view(request, id=None):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    local = get_object_or_404(LocalEstoque, id=id, empresa=empresa) if id else None

    if request.method == 'POST':
        form = LocalEstoqueForm(request.POST, instance=local)
        if form.is_valid():
            novo_local = form.save(commit=False)
            novo_local.empresa = empresa
            novo_local.save()
            messages.success(request, 'Local de estoque salvo com sucesso!')
            return redirect('local_estoque_list')
    else:
        form = LocalEstoqueForm(instance=local)

    return render(request, 'estoque/local_estoque_form.html', {'form': form, 'local': local})


@login_required
def especie_list(request):
    return render(request, 'estoque/especie_list.html', {'especies': Especie.objects.all()})


@ti_required
def especie_form_view(request, id=None):
    especie = get_object_or_404(Especie, id=id) if id else None
    if request.method == 'POST':
        form = EspecieForm(request.POST, instance=especie)
        if form.is_valid():
            form.save()
            return redirect('especie_list')
    else:
        form = EspecieForm(instance=especie)
    return render(request, 'estoque/especie_form.html', {'form': form})


@ti_required
def especie_delete(request, id):
    especie = get_object_or_404(Especie, id=id)
    if request.method == 'POST':
        try:
            especie.delete()
        except ProtectedError:
            pass
        return redirect('especie_list')
    return render(request, 'estoque/confirmar_exclusao.html', {'item': especie.nome, 'url_cancelar': 'especie_list'})


# --- MARCAS ---
@login_required
def marca_list(request):
    return render(request, 'estoque/marca_list.html', {'marcas': Marca.objects.all().order_by('nome')})


@ti_required
def marca_form_view(request, id=None):
    marca = get_object_or_404(Marca, id=id) if id else None
    if request.method == 'POST':
        form = MarcaForm(request.POST, instance=marca)
        if form.is_valid():
            form.save()
            messages.success(request, 'Marca salva com sucesso!')
            return redirect('marca_list')
    else:
        form = MarcaForm(instance=marca)
    return render(request, 'estoque/marca_form.html', {'form': form, 'marca': marca})


@login_required
def fornecedor_list(request):
    q = request.GET.get('q', '')
    forn = Fornecedor.objects.all()
    if q:
        forn = forn.filter(Q(nome__icontains=q) | Q(cnpj__icontains=q))
    return render(request, 'estoque/fornecedor_list.html', {'fornecedores': forn, 'q': q})


@ti_required
def fornecedor_form_view(request, id=None):
    f = get_object_or_404(Fornecedor, id=id) if id else None
    if request.method == 'POST':
        form = FornecedorForm(request.POST, instance=f)
        if form.is_valid():
            form.save()
            return redirect('fornecedor_list')
    else:
        form = FornecedorForm(instance=f)
    return render(request, 'estoque/fornecedor_form.html', {'form': form})


@ti_required
def fornecedor_delete(request, id):
    f = get_object_or_404(Fornecedor, id=id)
    if request.method == 'POST':
        try:
            f.delete()
        except ProtectedError:
            pass
        return redirect('fornecedor_list')
    return render(request, 'estoque/confirmar_exclusao.html', {'item': f.nome, 'url_cancelar': 'fornecedor_list'})


@login_required
def motivo_list(request):
    return render(request, 'estoque/motivo_list.html', {'motivos': MotivoBaixa.objects.all()})


@ti_required
def motivo_form_view(request, id=None):
    m = get_object_or_404(MotivoBaixa, id=id) if id else None
    if request.method == 'POST':
        form = MotivoBaixaForm(request.POST, instance=m)
        if form.is_valid():
            form.save()
            return redirect('motivo_list')
    else:
        form = MotivoBaixaForm(instance=m)
    return render(request, 'estoque/motivo_form.html', {'form': form})


# --- MOVIMENTAÇÕES ---
def check_movimento_bloqueado(entrada):
    for i in entrada.itens.all():
        if i.lote:
            if ItemSaida.objects.filter(produto=i.produto, lote=i.lote, saida__empresa=entrada.empresa).exists() or ItemBaixa.objects.filter(produto=i.produto, lote=i.lote, baixa__empresa=entrada.empresa).exists():
                return False
        else:
            if ItemSaida.objects.filter(produto=i.produto, saida__data_saida__gte=entrada.data_entrada, saida__empresa=entrada.empresa).exists() or ItemBaixa.objects.filter(produto=i.produto, baixa__data_baixa__gte=entrada.data_entrada, baixa__empresa=entrada.empresa).exists():
                return False
    return True


@login_required
def entrada_list(request):
    empresa_id = request.session.get('empresa_id')
    entradas = Entrada.objects.filter(empresa_id=empresa_id).order_by('-data_entrada')

    produto_id = request.GET.get('produto')
    if produto_id:
        entradas = entradas.filter(itens__produto_id=produto_id).distinct()

    produtos = Produto.objects.filter(ativo=True)

    context = {
        'entradas': entradas,
        'produtos': produtos,
        'produto_selecionado': int(produto_id) if produto_id and produto_id.isdigit() else None
    }
    return render(request, 'estoque/entrada_list.html', context)


@login_required
def entrada_detail(request, id):
    return render(request, 'estoque/entrada_detail.html', {'entrada': get_object_or_404(Entrada, id=id, empresa_id=request.session['empresa_id'])})


@login_required
def entrada_create(request):
    empresa = get_object_or_404(Empresa, id=request.session['empresa_id'])
    if request.method == 'POST':
        form = EntradaForm(request.POST)
        formset = ItemEntradaFormSet(request.POST)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                entrada = form.save(commit=False)
                if not entrada.nota_fiscal:
                    entrada.nota_fiscal = "S/N"
                entrada.empresa = empresa
                entrada.usuario_registro = request.user
                entrada.save()

                formset.instance = entrada
                itens = formset.save()

                afetados = set(i.produto for i in itens)
                for p in afetados:
                    p.atualizar_estoque(local=entrada.local)

            messages.success(request, 'Entrada registrada com sucesso!')
            return redirect('entrada_list')
    else:
        form = EntradaForm()
        formset = ItemEntradaFormSet()
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        form.fields['fornecedor'].queryset = Fornecedor.objects.filter(ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote, 'validade': p.controla_validade} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/entrada_form.html', {'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras)})


@login_required
def entrada_edit(request, id):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    entrada = get_object_or_404(Entrada, id=id, empresa=empresa)
    old_local = entrada.local

    if request.method == 'POST':
        form = EntradaForm(request.POST, instance=entrada)
        formset = ItemEntradaFormSet(request.POST, instance=entrada)
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                old_items = list(entrada.itens.all())
                entrada = form.save(commit=False)
                entrada.save()

                formset.instance = entrada
                itens = formset.save()

                HistoricoEntrada.objects.create(entrada=entrada, usuario=request.user, detalhes="Entrada editada.")

                afetados = set(i.produto for i in itens) | set(i.produto for i in old_items)
                for p in afetados:
                    if old_local:
                        p.atualizar_estoque(local=old_local)
                    p.atualizar_estoque(local=entrada.local)

            messages.success(request, 'Entrada atualizada com sucesso!')
            return redirect('entrada_list')
    else:
        form = EntradaForm(instance=entrada)
        formset = ItemEntradaFormSet(instance=entrada)
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        form.fields['fornecedor'].queryset = Fornecedor.objects.filter(ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote, 'validade': p.controla_validade} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/entrada_form.html', {'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras), 'entrada': entrada})


@login_required
def entrada_delete(request, id):
    empresa_id = request.session.get('empresa_id')
    entrada = get_object_or_404(Entrada, id=id, empresa_id=empresa_id)

    if request.method == 'POST':
        with transaction.atomic():
            auditoria = AuditoriaExclusao.objects.create(
                empresa_id=empresa_id, tipo_movimento='ENTRADA',
                identificador=f"NF: {entrada.nota_fiscal} - {entrada.fornecedor.nome}",
                usuario=request.user
            )
            afetados = []
            local_afetado = entrada.local
            for item in entrada.itens.all():
                ItemAuditoriaExclusao.objects.create(
                    auditoria=auditoria, produto_nome=item.produto.nome,
                    quantidade=item.quantidade, lote=item.lote, validade=item.validade
                )
                afetados.append(item.produto)

            entrada.delete()
            for p in set(afetados):
                if local_afetado:
                    p.atualizar_estoque(local=local_afetado)

        messages.success(request, 'Entrada excluída com sucesso!')
        return redirect('entrada_list')
    return render(request, 'estoque/entrada_confirm_delete.html', {'entrada': entrada})


@login_required
def saida_list(request):
    return render(request, 'estoque/saida_list.html', {'saidas': Saida.objects.filter(empresa_id=request.session['empresa_id']).order_by('-data_saida')})


@login_required
def saida_detail(request, id):
    return render(request, 'estoque/saida_detail.html', {'saida': get_object_or_404(Saida, id=id, empresa_id=request.session['empresa_id'])})


@login_required
def saida_create(request):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    if request.method == 'POST':
        form = SaidaForm(request.POST)
        formset = ItemSaidaFormSet(request.POST)

        if form.data.get('local'):
            formset.local_id = form.data.get('local')

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                saida = form.save(commit=False)
                saida.empresa_id = empresa_id
                saida.usuario_registro = request.user
                saida.save()

                formset.instance = saida
                itens = formset.save()

                afetados = set(i.produto for i in itens)
                for p in afetados:
                    p.atualizar_estoque(local=saida.local)

            messages.success(request, 'Saída registrada com sucesso!')
            return redirect('saida_list')
    else:
        form = SaidaForm()
        formset = ItemSaidaFormSet()
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, tipo='DISTRIBUICAO', ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/saida_form.html', {'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras)})


@login_required
def saida_edit(request, id):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    saida = get_object_or_404(Saida, id=id, empresa=empresa)
    old_local = saida.local

    if request.method == 'POST':
        form = SaidaForm(request.POST, instance=saida)
        formset = ItemSaidaFormSet(request.POST, instance=saida)

        if request.POST.get('local'):
            formset.local_id = request.POST.get('local')

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                old_items = list(saida.itens.all())
                saida = form.save(commit=False)
                saida.save()

                formset.instance = saida
                itens = formset.save()

                HistoricoSaida.objects.create(saida=saida, usuario=request.user, detalhes="Saída editada.")

                afetados = set(i.produto for i in itens) | set(i.produto for i in old_items)
                for p in afetados:
                    if old_local:
                        p.atualizar_estoque(local=old_local)
                    p.atualizar_estoque(local=saida.local)

            messages.success(request, 'Saída atualizada com sucesso!')
            return redirect('saida_list')
    else:
        form = SaidaForm(instance=saida)
        formset = ItemSaidaFormSet(instance=saida)
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, tipo='DISTRIBUICAO', ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/saida_form.html', {'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras), 'saida': saida})


@login_required
def saida_delete(request, id):
    empresa_id = request.session.get('empresa_id')
    saida = get_object_or_404(Saida, id=id, empresa_id=empresa_id)

    if request.method == 'POST':
        with transaction.atomic():
            auditoria = AuditoriaExclusao.objects.create(
                empresa_id=empresa_id, tipo_movimento='SAIDA',
                identificador=f"Atend: {saida.atendimento} - Cirurgia: {saida.aviso_cirurgia}",
                usuario=request.user
            )
            afetados = []
            local_afetado = saida.local
            for item in saida.itens.all():
                ItemAuditoriaExclusao.objects.create(
                    auditoria=auditoria, produto_nome=item.produto.nome,
                    quantidade=item.quantidade, lote=item.lote
                )
                afetados.append(item.produto)

            saida.delete()
            for p in set(afetados):
                if local_afetado:
                    p.atualizar_estoque(local=local_afetado)

        messages.success(request, 'Saída excluída com sucesso!')
        return redirect('saida_list')
    return render(request, 'estoque/saida_confirm_delete.html', {'saida': saida})


@login_required
def baixa_list(request):
    return render(request, 'estoque/baixa_list.html', {'baixas': Baixa.objects.filter(empresa_id=request.session['empresa_id']).order_by('-data_baixa')})


@login_required
def baixa_detail(request, id):
    return render(request, 'estoque/baixa_detail.html', {'baixa': get_object_or_404(Baixa, id=id, empresa_id=request.session['empresa_id'])})


@login_required
def baixa_create(request):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    if request.method == 'POST':
        form = BaixaForm(request.POST)
        formset = ItemBaixaFormSet(request.POST)

        if form.data.get('local'):
            formset.local_id = form.data.get('local')

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                baixa = form.save(commit=False)
                baixa.empresa_id = empresa_id
                baixa.usuario_registro = request.user
                baixa.save()

                formset.instance = baixa
                itens = formset.save()

                afetados = set(i.produto for i in itens)
                for p in afetados:
                    p.atualizar_estoque(local=baixa.local)

            messages.success(request, 'Baixa/Descarte registrado com sucesso!')
            return redirect('baixa_list')
    else:
        form = BaixaForm()
        formset = ItemBaixaFormSet()
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/baixa_form.html', {'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras)})


@login_required
def baixa_edit(request, id):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    baixa = get_object_or_404(Baixa, id=id, empresa=empresa)
    old_local = baixa.local

    if request.method == 'POST':
        form = BaixaForm(request.POST, instance=baixa)
        formset = ItemBaixaFormSet(request.POST, instance=baixa)

        if request.POST.get('local'):
            formset.local_id = request.POST.get('local')

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                old_items = list(baixa.itens.all())
                baixa = form.save(commit=False)
                baixa.save()

                formset.instance = baixa
                itens = formset.save()

                HistoricoBaixa.objects.create(baixa=baixa, usuario=request.user, detalhes="Baixa editada.")

                afetados = set(i.produto for i in itens) | set(i.produto for i in old_items)
                for p in afetados:
                    if old_local:
                        p.atualizar_estoque(local=old_local)
                    p.atualizar_estoque(local=baixa.local)

            messages.success(request, 'Baixa atualizada com sucesso!')
            return redirect('baixa_list')
    else:
        form = BaixaForm(instance=baixa)
        formset = ItemBaixaFormSet(instance=baixa)
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/baixa_form.html', {'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras), 'baixa': baixa})


@login_required
def baixa_delete(request, id):
    empresa_id = request.session.get('empresa_id')
    baixa = get_object_or_404(Baixa, id=id, empresa_id=empresa_id)

    if request.method == 'POST':
        with transaction.atomic():
            auditoria = AuditoriaExclusao.objects.create(
                empresa_id=empresa_id, tipo_movimento='BAIXA',
                identificador=f"Motivo: {baixa.motivo.nome}",
                usuario=request.user
            )
            afetados = []
            local_afetado = baixa.local
            for item in baixa.itens.all():
                ItemAuditoriaExclusao.objects.create(
                    auditoria=auditoria, produto_nome=item.produto.nome,
                    quantidade=item.quantidade, lote=item.lote
                )
                afetados.append(item.produto)

            baixa.delete()
            for p in set(afetados):
                if local_afetado:
                    p.atualizar_estoque(local=local_afetado)

        messages.success(request, 'Baixa excluída com sucesso!')
        return redirect('baixa_list')
    return render(request, 'estoque/baixa_confirm_delete.html', {'baixa': baixa})


@login_required
def api_lotes_produto(request, id):
    try:
        local_id = request.GET.get('local')

        if not local_id or local_id == 'undefined':
            return JsonResponse({'lotes': []})

        local_id = int(local_id)
        produto = get_object_or_404(Produto, id=id)

        entradas = ItemEntrada.objects.filter(produto=produto, entrada__local_id=local_id)
        saidas = ItemSaida.objects.filter(produto=produto, saida__local_id=local_id)
        baixas = ItemBaixa.objects.filter(produto=produto, baixa__local_id=local_id)
        transf_in = ItemTransferencia.objects.filter(produto=produto, transferencia__local_destino_id=local_id)
        transf_out = ItemTransferencia.objects.filter(produto=produto, transferencia__local_origem_id=local_id)
        manutencoes = Manutencao.objects.filter(produto=produto, local_id=local_id, status__in=['PENDENTE', 'DESCARTADO'])

        lotes_entrada = list(entradas.values_list('lote', flat=True).distinct())
        lotes_transf = list(transf_in.values_list('lote', flat=True).distinct())
        todos_lotes = set(lotes_entrada + lotes_transf)

        lotes_disponiveis = []
        for lote in todos_lotes:
            if not lote:
                continue

            e = entradas.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            ti = transf_in.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0

            s = saidas.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            b = baixas.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            to = transf_out.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0
            m = manutencoes.filter(lote=lote).aggregate(t=Sum('quantidade'))['t'] or 0

            saldo = (e + ti) - (s + b + to + m)
            if saldo > 0:
                lotes_disponiveis.append({'lote': lote, 'saldo': saldo})

        return JsonResponse({'lotes': lotes_disponiveis})

    except Exception as e:
        print(f"========== ERRO NA API DE LOTES: {e} ==========")
        return JsonResponse({'error': str(e)}, status=500)


# --- RELATÓRIOS ---
@login_required
def relatorios_list(request):
    return render(request, 'estoque/relatorios_list.html')


@login_required
def relatorio_kardex(request):
    empresa_id = request.session.get('empresa_id')
    produtos = Produto.objects.filter(ativo=True).order_by('nome')
    produto_id = request.GET.get('produto')

    context = {
        'produtos': produtos,
        'produto_id': int(produto_id) if produto_id else '',
        'data_inicial': request.GET.get('data_inicial'),
        'data_final': request.GET.get('data_final')
    }

    if produto_id and context['data_inicial'] and context['data_final']:
        produto_selecionado = get_object_or_404(Produto, id=produto_id)
        d_ini = make_aware(datetime.strptime(context['data_inicial'], '%Y-%m-%d'))
        d_fim = make_aware(datetime.strptime(context['data_final'], '%Y-%m-%d').replace(hour=23, minute=59, second=59))

        in_ant = ItemEntrada.objects.filter(produto=produto_selecionado, entrada__empresa_id=empresa_id, entrada__data_entrada__lt=d_ini).aggregate(t=Sum('quantidade'))['t'] or 0
        out_ant = ItemSaida.objects.filter(produto=produto_selecionado, saida__empresa_id=empresa_id, saida__data_saida__lt=d_ini).aggregate(t=Sum('quantidade'))['t'] or 0
        loss_ant = ItemBaixa.objects.filter(produto=produto_selecionado, baixa__empresa_id=empresa_id, baixa__data_baixa__lt=d_ini).aggregate(t=Sum('quantidade'))['t'] or 0
        manut_envio_ant = Manutencao.objects.filter(produto=produto_selecionado, empresa_id=empresa_id, data_envio__lt=d_ini.date()).aggregate(t=Sum('quantidade'))['t'] or 0

        manut_retorno_ant = 0
        manutencoes_reparadas = Manutencao.objects.filter(produto=produto_selecionado, empresa_id=empresa_id, status='REPARADO')
        for m in manutencoes_reparadas:
            dt_base = m.data_conclusao if m.data_conclusao else make_aware(datetime.combine(m.data_envio, datetime.min.time()))
            if dt_base < d_ini:
                manut_retorno_ant += m.quantidade

        saldo_anterior_calculado = in_ant - out_ant - loss_ant - manut_envio_ant + manut_retorno_ant
        saldo = saldo_anterior_calculado

        movs = []

        for e in ItemEntrada.objects.filter(produto=produto_selecionado, entrada__empresa_id=empresa_id, entrada__data_entrada__range=(d_ini, d_fim)):
            movs.append({'data': e.entrada.data_entrada, 'tipo': 'Entrada (NF)', 'documento': f"NF: {e.entrada.nota_fiscal or 'S/N'}", 'lote': e.lote, 'entrada': e.quantidade, 'saida': 0, 'usuario': e.entrada.usuario_registro.username})

        for s in ItemSaida.objects.filter(produto=produto_selecionado, saida__empresa_id=empresa_id, saida__data_saida__range=(d_ini, d_fim)):
            movs.append({'data': s.saida.data_saida, 'tipo': 'Saída (Consumo)', 'documento': f"Atend: {s.saida.atendimento} | Cir: {s.saida.aviso_cirurgia}", 'lote': s.lote, 'entrada': 0, 'saida': s.quantidade, 'usuario': s.saida.usuario_registro.username})

        for b in ItemBaixa.objects.filter(produto=produto_selecionado, baixa__empresa_id=empresa_id, baixa__data_baixa__range=(d_ini, d_fim)):
            movs.append({'data': b.baixa.data_baixa, 'tipo': 'Descarte', 'documento': b.baixa.motivo.nome, 'lote': b.lote, 'entrada': 0, 'saida': b.quantidade, 'usuario': b.baixa.usuario_registro.username})

        for m in Manutencao.objects.filter(produto=produto_selecionado, empresa_id=empresa_id, data_envio__range=(d_ini.date(), d_fim.date())):
            data_envio_dt = make_aware(datetime.combine(m.data_envio, datetime.min.time()))
            movs.append({'data': data_envio_dt, 'tipo': 'Saída (Envio Manut.)', 'documento': f"Defeito: {m.defeito.nome}", 'lote': m.lote, 'entrada': 0, 'saida': m.quantidade, 'usuario': m.usuario_registro.username})

        for m in manutencoes_reparadas:
            dt_base = m.data_conclusao if m.data_conclusao else make_aware(datetime.combine(m.data_envio, datetime.min.time()))
            if d_ini <= dt_base <= d_fim:
                usuario_conclusao = m.usuario_conclusao.username if m.usuario_conclusao else 'Sistema'
                movs.append({'data': dt_base, 'tipo': 'Entrada (Retorno Manut.)', 'documento': "Item Reparado", 'lote': m.lote, 'entrada': m.quantidade, 'saida': 0, 'usuario': usuario_conclusao})

        movs.sort(key=lambda x: x['data'])
        for m in movs:
            saldo += m['entrada'] - m['saida']
            m['saldo'] = saldo

        context.update({
            'movimentacoes': movs,
            'saldo_anterior': saldo_anterior_calculado,
            'produto_selecionado': produto_selecionado,
            'data_inicial_formatada': d_ini.strftime('%d/%m/%Y'),
            'data_final_formatada': d_fim.strftime('%d/%m/%Y')
        })

    return render(request, 'estoque/relatorio_kardex.html', context)


@login_required
def relatorio_entradas(request):
    empresa_id = request.session.get('empresa_id')
    context = {
        'produtos': Produto.objects.filter(ativo=True).order_by('nome'),
        'especies': Especie.objects.filter(ativo=True).order_by('nome'),
        'produto_id': request.GET.get('produto', ''),
        'especie_id': request.GET.get('especie', ''),
        'data_inicial': request.GET.get('data_inicial'),
        'data_final': request.GET.get('data_final')
    }
    if context['data_inicial']:
        d_ini = make_aware(datetime.strptime(context['data_inicial'], '%Y-%m-%d'))
        d_fim = make_aware(datetime.strptime(context['data_final'], '%Y-%m-%d').replace(hour=23, minute=59, second=59))
        q = ItemEntrada.objects.filter(entrada__empresa_id=empresa_id, entrada__data_entrada__range=(d_ini, d_fim)).order_by('entrada__data_entrada')
        if context['especie_id']:
            q = q.filter(produto__especie_id=context['especie_id'])
        if context['produto_id']:
            q = q.filter(produto_id=context['produto_id'])
        context.update({
            'itens': q,
            'total_qtd': sum(i.quantidade for i in q),
            'data_inicial_formatada': d_ini.strftime('%d/%m/%Y'),
            'data_final_formatada': d_fim.strftime('%d/%m/%Y'),
            'produto_selecionado': get_object_or_404(Produto, id=context['produto_id']) if context['produto_id'] else None,
            'especie_selecionada': get_object_or_404(Especie, id=context['especie_id']) if context['especie_id'] else None
        })
    return render(request, 'estoque/relatorio_entradas.html', context)


@login_required
def relatorio_saidas(request):
    empresa_id = request.session.get('empresa_id')
    context = {
        'produtos': Produto.objects.filter(ativo=True).order_by('nome'),
        'especies': Especie.objects.filter(ativo=True).order_by('nome'),
        'produto_id': request.GET.get('produto', ''),
        'especie_id': request.GET.get('especie', ''),
        'data_inicial': request.GET.get('data_inicial'),
        'data_final': request.GET.get('data_final')
    }
    if context['data_inicial']:
        d_ini = make_aware(datetime.strptime(context['data_inicial'], '%Y-%m-%d'))
        d_fim = make_aware(datetime.strptime(context['data_final'], '%Y-%m-%d').replace(hour=23, minute=59, second=59))
        q = ItemSaida.objects.filter(saida__empresa_id=empresa_id, saida__data_saida__range=(d_ini, d_fim)).order_by('saida__data_saida')
        if context['especie_id']:
            q = q.filter(produto__especie_id=context['especie_id'])
        if context['produto_id']:
            q = q.filter(produto_id=context['produto_id'])
        context.update({
            'itens': q,
            'total_qtd': sum(i.quantidade for i in q),
            'data_inicial_formatada': d_ini.strftime('%d/%m/%Y'),
            'data_final_formatada': d_fim.strftime('%d/%m/%Y'),
            'produto_selecionado': get_object_or_404(Produto, id=context['produto_id']) if context['produto_id'] else None,
            'especie_selecionada': get_object_or_404(Especie, id=context['especie_id']) if context['especie_id'] else None
        })
    return render(request, 'estoque/relatorio_saidas.html', context)


@login_required
def relatorio_baixas(request):
    empresa_id = request.session.get('empresa_id')
    context = {
        'produtos': Produto.objects.filter(ativo=True).order_by('nome'),
        'especies': Especie.objects.filter(ativo=True).order_by('nome'),
        'motivos': MotivoBaixa.objects.all(),
        'produto_id': request.GET.get('produto', ''),
        'especie_id': request.GET.get('especie', ''),
        'motivo_id': request.GET.get('motivo', ''),
        'data_inicial': request.GET.get('data_inicial'),
        'data_final': request.GET.get('data_final')
    }
    if context['data_inicial']:
        d_ini = make_aware(datetime.strptime(context['data_inicial'], '%Y-%m-%d'))
        d_fim = make_aware(datetime.strptime(context['data_final'], '%Y-%m-%d').replace(hour=23, minute=59, second=59))
        q = ItemBaixa.objects.filter(baixa__empresa_id=empresa_id, baixa__data_baixa__range=(d_ini, d_fim)).order_by('baixa__data_baixa')
        if context['motivo_id']:
            q = q.filter(baixa__motivo_id=context['motivo_id'])
        if context['especie_id']:
            q = q.filter(produto__especie_id=context['especie_id'])
        if context['produto_id']:
            q = q.filter(produto_id=context['produto_id'])
        context.update({
            'itens': q,
            'total_qtd': sum(i.quantidade for i in q),
            'data_inicial_formatada': d_ini.strftime('%d/%m/%Y'),
            'data_final_formatada': d_fim.strftime('%d/%m/%Y'),
            'produto_selecionado': get_object_or_404(Produto, id=context['produto_id']) if context['produto_id'] else None,
            'especie_selecionada': get_object_or_404(Especie, id=context['especie_id']) if context['especie_id'] else None,
            'motivo_selecionado': get_object_or_404(MotivoBaixa, id=context['motivo_id']) if context['motivo_id'] else None
        })
    return render(request, 'estoque/relatorio_baixas.html', context)


@login_required
def relatorio_manutencao(request):
    empresa_id = request.session.get('empresa_id')

    context = {
        'data_inicial': request.GET.get('data_inicial'),
        'data_final': request.GET.get('data_final'),
        'status_filter': request.GET.get('status', '')
    }

    if context['data_inicial'] and context['data_final']:
        d_ini = make_aware(datetime.strptime(context['data_inicial'], '%Y-%m-%d'))
        d_fim = make_aware(datetime.strptime(context['data_final'], '%Y-%m-%d').replace(hour=23, minute=59, second=59))

        q = Manutencao.objects.filter(empresa_id=empresa_id, data_envio__range=(d_ini.date(), d_fim.date())).order_by('data_envio')

        if context['status_filter']:
            q = q.filter(status=context['status_filter'])

        context.update({
            'itens': q,
            'total_qtd': sum(i.quantidade for i in q),
            'data_inicial_formatada': d_ini.strftime('%d/%m/%Y'),
            'data_final_formatada': d_fim.strftime('%d/%m/%Y')
        })

    return render(request, 'estoque/relatorio_manutencao.html', context)


# --- MANUTENÇÃO E CADASTROS ---
@login_required
def defeito_list(request):
    return render(request, 'estoque/defeito_list.html', {'defeitos': Defeito.objects.all()})


@ti_required
def defeito_form_view(request, id=None):
    defeito = get_object_or_404(Defeito, id=id) if id else None
    if request.method == 'POST':
        form = DefeitoForm(request.POST, instance=defeito)
        if form.is_valid():
            form.save()
            return redirect('defeito_list')
    else:
        form = DefeitoForm(instance=defeito)
    return render(request, 'estoque/defeito_form.html', {'form': form})


@login_required
def especialidade_list(request):
    return render(request, 'estoque/especialidade_list.html', {'especialidades': Especialidade.objects.all()})


@ti_required
def especialidade_form_view(request, id=None):
    especialidade = get_object_or_404(Especialidade, id=id) if id else None
    if request.method == 'POST':
        form = EspecialidadeForm(request.POST, instance=especialidade)
        if form.is_valid():
            form.save()
            return redirect('especialidade_list')
    else:
        form = EspecialidadeForm(instance=especialidade)
    return render(request, 'estoque/especialidade_form.html', {'form': form})


@login_required
def manutencao_list(request):
    empresa_id = request.session.get('empresa_id')
    manutencoes = Manutencao.objects.filter(empresa_id=empresa_id).order_by('-data_registro')

    status_filter = request.GET.get('status', '')
    if status_filter == 'pendente':
        manutencoes = manutencoes.filter(status='PENDENTE')
    elif status_filter == 'concluido':
        manutencoes = manutencoes.filter(status__in=['REPARADO', 'DESCARTADO'])

    return render(request, 'estoque/manutencao_list.html', {
        'manutencoes': manutencoes,
        'status_filter': status_filter
    })


@login_required
def manutencao_create(request):
    empresa = get_object_or_404(Empresa, id=request.session['empresa_id'])

    if request.method == 'POST':
        form = ManutencaoEnvioForm(request.POST, request.FILES, initial={'empresa': empresa})
        if form.is_valid():
            with transaction.atomic():
                manutencao = form.save(commit=False)
                manutencao.empresa = empresa
                manutencao.usuario_registro = request.user
                manutencao.status = 'PENDENTE'
                manutencao.save()

                manutencao.produto.atualizar_estoque(local=manutencao.local)
                messages.success(request, 'Item enviado para manutenção com sucesso!')
                return redirect('manutencao_list')
    else:
        form = ManutencaoEnvioForm(initial={'empresa': empresa})
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        form.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/manutencao_form.html', {'form': form, 'produtos_regras_json': json.dumps(regras)})


@login_required
def manutencao_edit(request, id):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)
    manutencao = get_object_or_404(Manutencao, id=id, empresa_id=empresa_id)

    old_local = manutencao.local
    old_produto = manutencao.produto

    if request.method == 'POST':
        form = ManutencaoEnvioForm(request.POST, request.FILES, instance=manutencao, initial={'empresa': empresa})
        if form.is_valid():
            with transaction.atomic():
                manutencao = form.save()

                if old_produto and old_local:
                    old_produto.atualizar_estoque(local=old_local)
                manutencao.produto.atualizar_estoque(local=manutencao.local)

                messages.success(request, 'Manutenção atualizada com sucesso!')
                return redirect('manutencao_list')
    else:
        form = ManutencaoEnvioForm(instance=manutencao, initial={'empresa': empresa})
        form.fields['local'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        form.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/manutencao_form.html', {'form': form, 'produtos_regras_json': json.dumps(regras), 'manutencao': manutencao})


@login_required
def manutencao_delete(request, id):
    empresa = get_object_or_404(Empresa, id=request.session['empresa_id'])
    manutencao = get_object_or_404(Manutencao, id=id, empresa=empresa, status='PENDENTE')

    if request.method == 'POST':
        with transaction.atomic():
            audit = AuditoriaExclusao.objects.create(
                empresa=empresa,
                tipo_movimento='MANUTENCAO',
                identificador=f"Canc. Envio #{manutencao.id} - Defeito: {manutencao.defeito.nome}",
                usuario=request.user
            )
            ItemAuditoriaExclusao.objects.create(
                auditoria=audit,
                produto_nome=manutencao.produto.nome,
                quantidade=manutencao.quantidade,
                lote=manutencao.lote
            )

            produto = manutencao.produto
            local_afetado = manutencao.local
            manutencao.delete()
            if local_afetado:
                produto.atualizar_estoque(local=local_afetado)
            messages.success(request, 'Solicitação excluída. O item retornou ao estoque com sucesso.')
        return redirect('manutencao_list')

    return render(request, 'estoque/confirmar_exclusao.html', {'item': f'o envio para manutenção do produto {manutencao.produto.nome}', 'url_cancelar': 'manutencao_list'})


@login_required
def manutencao_concluir(request, id):
    empresa = get_object_or_404(Empresa, id=request.session['empresa_id'])
    manutencao = get_object_or_404(Manutencao, id=id, empresa=empresa, status='PENDENTE')

    if request.method == 'POST':
        form = ManutencaoConclusaoForm(request.POST, request.FILES, instance=manutencao)
        if form.is_valid():
            with transaction.atomic():
                acao = form.cleaned_data['acao']
                if acao == 'reparar':
                    manutencao.status = 'REPARADO'
                    manutencao.justificativa_descarte = ''
                else:
                    manutencao.status = 'DESCARTADO'
                    if manutencao.foto_reparo:
                        manutencao.foto_reparo.delete()

                manutencao.usuario_conclusao = request.user
                manutencao.data_conclusao = timezone.now()
                manutencao.save()

                if acao == 'reparar' and manutencao.local:
                    manutencao.produto.atualizar_estoque(local=manutencao.local)

                messages.success(request, 'Manutenção concluída com sucesso!')
                return redirect('manutencao_list')
    else:
        form = ManutencaoConclusaoForm(instance=manutencao)

    return render(request, 'estoque/manutencao_concluir.html', {'form': form, 'manutencao': manutencao})


@login_required
def manutencao_detail(request, id):
    empresa = get_object_or_404(Empresa, id=request.session['empresa_id'])
    manutencao = get_object_or_404(Manutencao, id=id, empresa=empresa)
    return render(request, 'estoque/manutencao_detail.html', {'manutencao': manutencao})


# --- TRANSFERÊNCIAS DE ESTOQUE ---
@login_required
def transferencia_list(request):
    empresa_id = request.session.get('empresa_id')
    transferencias = Transferencia.objects.filter(empresa_id=empresa_id).order_by('-data_transferencia')
    return render(request, 'estoque/transferencia_list.html', {'transferencias': transferencias})


@login_required
def transferencia_create(request):
    empresa_id = request.session.get('empresa_id')
    empresa = get_object_or_404(Empresa, id=empresa_id)

    if request.method == 'POST':
        form = TransferenciaForm(request.POST)
        formset = ItemTransferenciaFormSet(request.POST)

        if request.POST.get('local_origem'):
            formset.local_id = request.POST.get('local_origem')

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                transf = form.save(commit=False)
                transf.empresa = empresa
                transf.usuario_registro = request.user
                transf.save()

                formset.instance = transf
                itens = formset.save()

                afetados = set(i.produto for i in itens)
                for p in afetados:
                    p.atualizar_estoque(local=transf.local_origem)
                    p.atualizar_estoque(local=transf.local_destino)

            messages.success(request, 'Transferência de estoque realizada com sucesso!')
            return redirect('transferencia_list')
    else:
        form = TransferenciaForm()
        formset = ItemTransferenciaFormSet()

        form.fields['local_origem'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        form.fields['local_destino'].queryset = LocalEstoque.objects.filter(empresa=empresa, ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/transferencia_form.html', {
        'form': form,
        'formset': formset,
        'produtos_regras_json': json.dumps(regras)
    })


def checar_bloqueio_transferencia(transf):
    """
    Verifica se a transferência pode ser desfeita.
    Se o Destino já tiver consumido/movimentado a peça a ponto de ter um saldo menor
    do que o recebido, a edição/exclusão é bloqueada.
    """
    for item in transf.itens.all():
        p = item.produto
        lote = item.lote
        local = transf.local_destino

        entradas = ItemEntrada.objects.filter(produto=p, entrada__local=local)
        saidas = ItemSaida.objects.filter(produto=p, saida__local=local)
        baixas = ItemBaixa.objects.filter(produto=p, baixa__local=local)
        transf_in = ItemTransferencia.objects.filter(produto=p, transferencia__local_destino=local)
        transf_out = ItemTransferencia.objects.filter(produto=p, transferencia__local_origem=local)
        manuts = Manutencao.objects.filter(produto=p, local=local, status__in=['PENDENTE', 'DESCARTADO'])

        if p.controla_lote and lote:
            entradas = entradas.filter(lote=lote)
            saidas = saidas.filter(lote=lote)
            baixas = baixas.filter(lote=lote)
            transf_in = transf_in.filter(lote=lote)
            transf_out = transf_out.filter(lote=lote)
            manuts = manuts.filter(lote=lote)

        e = entradas.aggregate(t=Sum('quantidade'))['t'] or 0
        s = saidas.aggregate(t=Sum('quantidade'))['t'] or 0
        b = baixas.aggregate(t=Sum('quantidade'))['t'] or 0
        ti = transf_in.aggregate(t=Sum('quantidade'))['t'] or 0
        to = transf_out.aggregate(t=Sum('quantidade'))['t'] or 0
        m = manuts.aggregate(t=Sum('quantidade'))['t'] or 0

        saldo_atual_destino = (e + ti) - (s + b + to + m)

        if saldo_atual_destino < item.quantidade:
            return False, f"O produto {p.nome} (Lote: {lote or 'Geral'}) já foi consumido ou movimentado no destino ({local.nome})."

    return True, ""


@login_required
def transferencia_edit(request, id):
    empresa_id = request.session.get('empresa_id')
    transf = get_object_or_404(Transferencia, id=id, empresa_id=empresa_id)

    pode_editar, mensagem_erro = checar_bloqueio_transferencia(transf)
    if not pode_editar:
        messages.error(request, f"Edição Bloqueada: {mensagem_erro}")
        return redirect('transferencia_list')

    if request.method == 'POST':
        form = TransferenciaForm(request.POST, instance=transf)
        formset = ItemTransferenciaFormSet(request.POST, instance=transf)

        if request.POST.get('local_origem'):
            formset.local_id = request.POST.get('local_origem')

        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                old_items = list(transf.itens.all())

                transf = form.save(commit=False)
                transf.usuario_registro = request.user
                transf.save()

                formset.instance = transf
                itens = formset.save()

                HistoricoTransferencia.objects.create(transferencia=transf, usuario=request.user, detalhes="Transferência editada.")

                afetados = set(i.produto for i in itens) | set(i.produto for i in old_items)
                for p in afetados:
                    p.atualizar_estoque(local=transf.local_origem)
                    p.atualizar_estoque(local=transf.local_destino)

            messages.success(request, 'Transferência atualizada com sucesso!')
            return redirect('transferencia_list')
    else:
        form = TransferenciaForm(instance=transf)
        formset = ItemTransferenciaFormSet(instance=transf)

        form.fields['local_origem'].queryset = LocalEstoque.objects.filter(empresa_id=empresa_id, ativo=True)
        form.fields['local_destino'].queryset = LocalEstoque.objects.filter(empresa_id=empresa_id, ativo=True)
        for f in formset.forms:
            f.fields['produto'].queryset = Produto.objects.filter(ativo=True)

    regras = {p.id: {'lote': p.controla_lote} for p in Produto.objects.filter(ativo=True)}
    return render(request, 'estoque/transferencia_form.html', {
        'form': form, 'formset': formset, 'produtos_regras_json': json.dumps(regras), 'transferencia': transf
    })


@login_required
def transferencia_delete(request, id):
    empresa_id = request.session.get('empresa_id')
    transf = get_object_or_404(Transferencia, id=id, empresa_id=empresa_id)

    pode_excluir, mensagem_erro = checar_bloqueio_transferencia(transf)
    if not pode_excluir:
        messages.error(request, f"Exclusão Bloqueada: {mensagem_erro}")
        return redirect('transferencia_list')

    if request.method == 'POST':
        with transaction.atomic():
            auditoria = AuditoriaExclusao.objects.create(
                empresa_id=empresa_id, tipo_movimento='TRANSFERENCIA',
                identificador=f"Transf. #{transf.id} (De: {transf.local_origem.nome} Para: {transf.local_destino.nome})",
                usuario=request.user
            )
            afetados = []
            locais_afetados = [transf.local_origem, transf.local_destino]

            for item in transf.itens.all():
                ItemAuditoriaExclusao.objects.create(
                    auditoria=auditoria, produto_nome=item.produto.nome,
                    quantidade=item.quantidade, lote=item.lote
                )
                afetados.append(item.produto)

            transf.delete()

            for p in set(afetados):
                for loc in locais_afetados:
                    p.atualizar_estoque(local=loc)

        messages.success(request, 'Transferência excluída! Os saldos retornaram ao estoque de origem.')
        return redirect('transferencia_list')

    return render(request, 'estoque/transferencia_confirm_delete.html', {'transferencia': transf})


# ==========================================
# BACKUP E RESTAURAÇÃO COMPLETA DA BASE (TI)
# ==========================================

@ti_required
def sistema_backup_view(request):
    return render(request, 'estoque/backup_sistema.html')


@ti_required
def sistema_backup_download(request):
    """
    Gera um arquivo .zip contendo toda a base de dados (JSON UTF-8)
    e os arquivos físicos de mídia (fotos de manutenção).
    """
    try:
        json_buffer = io.StringIO()
        call_command(
            'dumpdata',
            exclude=['contenttypes', 'auth.permission', 'sessions', 'admin.logentry'],
            indent=2,
            use_natural_foreign_keys=True,
            stdout=json_buffer
        )

        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('backup_dados.json', json_buffer.getvalue().encode('utf-8'))

            media_root = Path(settings.MEDIA_ROOT)
            if media_root.exists():
                for root, _, files in os.walk(media_root):
                    for filename in files:
                        file_path = Path(root) / filename
                        arcname = Path('media') / file_path.relative_to(media_root)
                        zf.write(file_path, arcname.as_posix())

        zip_buffer.seek(0)
        timestamp = timezone.localtime().strftime('%Y%m%d_%H%M%S')
        response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="backup_opme_{timestamp}.zip"'
        return response

    except Exception as e:
        messages.error(request, f'Erro ao gerar o backup da base de dados: {e}')
        return redirect('sistema_backup')


@ti_required
def sistema_backup_restore(request):
    """
    Restaura a base de dados (e fotos de mídia) a partir de um .zip gerado pelo sistema
    (ou diretamente de um .json do dumpdata), com rollback automático em caso de erro.
    """
    if request.method != 'POST':
        return redirect('sistema_backup')

    arquivo = request.FILES.get('arquivo_backup')
    confirmacao = request.POST.get('confirmar_restauracao')

    if not arquivo or confirmacao != 'SIM':
        messages.error(request, 'Envie um arquivo válido e marque a confirmação antes de restaurar.')
        return redirect('sistema_backup')

    tmp_novo_json = None
    tmp_safety_json = None
    zip_bytes = None

    try:
        nome_arq = arquivo.name.lower()

        if nome_arq.endswith('.zip'):
            zip_bytes = io.BytesIO(arquivo.read())
            with zipfile.ZipFile(zip_bytes, 'r') as zf:
                if 'backup_dados.json' not in zf.namelist():
                    messages.error(request, 'Arquivo .zip inválido: não contém backup_dados.json.')
                    return redirect('sistema_backup')
                dados_bytes = zf.read('backup_dados.json')
        elif nome_arq.endswith('.json'):
            dados_bytes = arquivo.read()
        else:
            messages.error(request, 'Formato não suportado. Envie um arquivo .zip ou .json gerado pelo sistema.')
            return redirect('sistema_backup')

        dados_parsed = json.loads(dados_bytes.decode('utf-8'))
        if not isinstance(dados_parsed, list) or not any(
            isinstance(obj, dict) and obj.get('model') == 'estoque.usuario' for obj in dados_parsed
        ):
            messages.error(request, 'Backup inválido ou incompleto: nenhum registro de usuário encontrado no arquivo.')
            return redirect('sistema_backup')

        safety_buf = io.StringIO()
        call_command(
            'dumpdata',
            exclude=['contenttypes', 'auth.permission', 'sessions', 'admin.logentry'],
            use_natural_foreign_keys=True,
            stdout=safety_buf
        )
        with tempfile.NamedTemporaryFile(mode='wb', suffix='.json', delete=False) as sf:
            sf.write(safety_buf.getvalue().encode('utf-8'))
            tmp_safety_json = sf.name

        with tempfile.NamedTemporaryFile(mode='wb', suffix='.json', delete=False) as nf:
            nf.write(dados_bytes)
            tmp_novo_json = nf.name

        try:
            call_command('flush', '--no-input')
            call_command('loaddata', tmp_novo_json)
        except Exception as restore_err:
            call_command('flush', '--no-input')
            call_command('loaddata', tmp_safety_json)
            raise RuntimeError(f'Falha ao importar os dados (banco restaurado ao estado anterior): {restore_err}')

        if zip_bytes is not None:
            zip_bytes.seek(0)
            media_root = Path(settings.MEDIA_ROOT).resolve()
            media_root.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_bytes, 'r') as zf:
                for member in zf.infolist():
                    if member.is_dir() or not member.filename.startswith('media/'):
                        continue
                    rel_path = member.filename[len('media/'):]
                    target_path = (media_root / rel_path).resolve()
                    if not str(target_path).startswith(str(media_root)):
                        continue
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, 'r') as src, open(target_path, 'wb') as dst:
                        dst.write(src.read())

        messages.success(request, 'Base de dados restaurada com sucesso! Faça login novamente com as credenciais da base restaurada.')
        return redirect('login')

    except Exception as e:
        messages.error(request, f'Erro na restauração: {e}')
        return redirect('sistema_backup')

    finally:
        for path_tmp in (tmp_novo_json, tmp_safety_json):
            if path_tmp and os.path.exists(path_tmp):
                try:
                    os.unlink(path_tmp)
                except OSError:
                    pass