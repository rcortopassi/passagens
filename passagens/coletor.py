#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Coletor de passagens a partir de BSB, ida e volta, em tres grupos (abas):
  - Europa: Lyon, Genebra e Lisboa, 2 adultos (o painel original), janela
    FIXA da viagem de 2027;
  - Sao Paulo: Congonhas (CGH), 1 adulto;
  - Rio de Janeiro: Santos Dumont (SDU) e Galeao (GIG), 2 adultos;
  - Belo Horizonte (CNF) foi acompanhado de 17/08 a 02/10/2026; passagem comprada,
    saiu da coleta (historico preservado).
As abas de Sao Paulo e Rio nao tem viagem marcada: o objetivo e ir QUANDO
ESTIVER BARATO. A janela delas e ROLANTE (partidas de amanha ate ROL_DIAS a
frente, estadias curtas) e anda sozinha a cada rodada. Belo Horizonte e o
oposto: a viagem ja tem data (8 a 10 de janeiro de 2027), entao o painel
vigia UM par so, do jeito que ele for. Mesma analise para todos.

Fonte: Google Flights, por duas portas (reconhecimento de 05/08/2026):
  1. Busca completa: GET /travel/flights?tfs=<protobuf> devolve HTML com o bloco
     AF_initDataCallback ds:1, que traz os itinerarios completos (companhias,
     escalas, horarios, duracao, preco total 2 adultos em BRL) e o bloco de
     "price insights" (preco atual x faixa tipica da rota).
  2. GetCalendarPicker (RPC): calendario de ~84 dias em uma chamada, por
     duracao. So funciona para rota com cache global (LIS e as domesticas
     CGH, SDU e GIG, conferido em 08/08/2026: 77 datas cada). LYS e GVA nao
     tem cache nem na interface oficial: o radar delas e por busca completa
     rotativa, que de qualquer forma alimenta a serie por companhia.

Janela do usuario: partidas de 01/01/2027 a 18/03/2027, estadia de 7 a 14
noites (centro em 10), viagem inteira terminando ate 25/03/2027 (fim da
Quaresma, assumido Quinta-feira Santa).

Regras herdadas dos outros coletores (precos, takemehome):
  - Fonte que volta vazia e FALHA, nao sucesso (challenge vem com HTTP 200).
  - Historico nunca sobrescreve: acrescenta. Um ponto por dia por serie.
  - Dois donos escrevem no mesmo historico (Actions + Mac): antes de coletar,
    compara com o publicado e parte do que tiver a coleta MAIS RECENTE.
  - Campo ausente nunca vira zero.
"""
import base64
import json
import os
import re
import sys
import time
import random
from datetime import date, datetime, timedelta, timezone

from curl_cffi import requests as rq

AQUI = os.path.dirname(os.path.abspath(__file__))
HISTORICO = os.path.join(AQUI, "historico.json")
PUBLICADO = "https://rafaelcortopassi.pythonanywhere.com/passagens/historico.json"

# Descanso no Brasil (28/12/2026, a pedido): Fortaleza, Recife, Joao Pessoa,
# Fernando de Noronha, Natal, Maceio, Salvador e Florianopolis. Sem viagem marcada, janela
# rolante como as domesticas, estadias de 3 a 7 noites, 2 adultos.
LAZER = ("FOR", "REC", "JPA", "FEN", "NAT", "MCZ", "SSA", "FLN")
DESTINOS = ("LYS", "GVA", "LIS", "CGH", "SDU", "GIG") + LAZER
NOME_DESTINO = {"LYS": "Lyon", "GVA": "Genebra", "LIS": "Lisboa",
                "CGH": "Congonhas", "SDU": "Santos Dumont", "GIG": "Galeão",
                "CNF": "Belo Horizonte", "FOR": "Fortaleza", "REC": "Recife",
                "JPA": "João Pessoa", "FEN": "Fernando de Noronha",
                "NAT": "Natal", "MCZ": "Maceió", "SSA": "Salvador",
                "FLN": "Florianópolis"}
ORIGEM = "BSB"
# Passageiros por destino: so Congonhas e de 1 adulto; o resto, 2.
ADULTOS = {"LYS": 2, "GVA": 2, "LIS": 2, "CGH": 1, "SDU": 2, "GIG": 2,
           "CNF": 2}
# Rotas com cache de calendario no Google: lidas inteiras a cada rodada.
# LYS e GVA nao tem cache e seguem no rodizio de buscas completas.
CAL_DESTINOS = ("LIS", "CGH", "SDU", "GIG") + LAZER
ROTATIVOS = ("LYS", "GVA")

# Janela da viagem da EUROPA (fixa)
PARTIDA_INI = date(2027, 1, 1)
VOLTA_MAX = date(2027, 3, 25)      # fim da Quaresma (Quinta-feira Santa)
DUR_MIN, DUR_MAX = 7, 14           # noites
PARTIDA_FIM = VOLTA_MAX - timedelta(days=DUR_MIN)   # 2027-03-18

# Janela ROLANTE das rotas domesticas: sem viagem marcada, a ideia e enxergar
# quando esta barato para ir. Anda um dia por dia, sozinha.
DOMESTICOS = ("CGH", "SDU", "GIG") + LAZER
ROL_DIAS = 120                     # horizonte de partidas (~4 meses)
ROL_DUR_MIN, ROL_DUR_MAX = 2, 7    # noites (escapada curta a uma semana)

# Destinos de DATA MARCADA: um par (ida, volta) unico, sem janela para varrer.
# Belo Horizonte entrou assim em 17/08/2026, a pedido do usuario: a viagem ja
# tem data, entao nao ha grade de datas a comparar; o painel vigia o preco
# daquele par ao longo do tempo e avisa quando ele cair abaixo da propria
# media. Confins (CNF) e o unico aeroporto util: BSB-Pampulha (PLU) nao tem
# voo (conferido em 17/08/2026, em tres datas diferentes) e o codigo de
# metropole BHZ nao e aceito por esta RPC.
# Belo Horizonte saiu em 02/10/2026 (passagem comprada). Dicionario vazio
# mantido para quando entrar outra viagem de data marcada.
FIXOS = {}

# --- Aba Lua de mel (21/08/2026): caca a oportunidade para a viagem do casal.
# Roma e o alvo (qualquer lugar da Italia serve: FCO e MXP), com comparadores
# europeus (CDG, MAD, BCN, BER, FRA) e dois de fora (LAX, YYZ), a partir de
# TRES origens: Brasilia, Sao Paulo (GRU) e Rio (GIG). 2 adultos, 7 a 12
# noites, partidas ao longo de 2027. A chave da rota embute a origem quando
# nao e BSB: "FCO" = BSB->FCO, "GRU:FCO" = GRU->FCO.
# Reconhecimento de 21/08/2026: TODAS as rotas testadas tem cache de
# calendario no Google (90 dias por chamada), entao o radar e 100% por
# calendario, sem rodizio de buscas completas. A RPC REJEITA faixa de duracao
# ([7,12] volta vazio; so [dur,dur] funciona), por isso a grade e fatiada.
# Cancun (CUN) e Sao Francisco (SFO) entraram em 28/12/2026, a pedido.
LUA_IATAS = ("FCO", "MXP", "CDG", "MAD", "BCN", "BER", "FRA", "LAX", "YYZ",
             "CUN", "SFO",
             # Havai (28/12/2026): Maui, Kauai, Honolulu, Kona e Hilo; no painel
             # os cinco aeroportos aparecem juntos, numa cidade so ("Havai").
             "OGG", "LIH", "HNL", "KOA", "ITO",
             # 01/01/2027: o painel passou a ser por regiao. Lisboa e Atenas entram
             # tambem por GRU e GIG; Buenos Aires, Lima, Montevideu e Santiago, novos.
             "LIS", "ATH", "EZE", "LIM", "MVD", "SCL")
LUA_ROTAS = tuple(f"{p}{d}" for p in ("", "GRU:", "GIG:") for d in LUA_IATAS)
LUA_INI, LUA_FIM = date(2027, 1, 1), date(2027, 11, 30)
LUA_VOLTA_MAX = date(2027, 12, 12)
LUA_DMIN, LUA_DMAX = 7, 12
# Janelas-trimestre do radar. A grade e de tarefas (rota, janela, duracao),
# lidas LUA_POR_RODADA por rodada, em rodizio (ver o orcamento mais abaixo).
LUA_JANELAS = ((date(2027, 1, 1), date(2027, 3, 31)),
               (date(2027, 4, 1), date(2027, 6, 30)),
               (date(2027, 7, 1), date(2027, 9, 30)),
               (date(2027, 10, 1), date(2027, 11, 30)))
# Posicionamento: quando a oferta boa sai de GRU ou GIG, o custo real inclui
# chegar la. Rotas auxiliares BSB<->hub com 2 adultos, sondadas nas MESMAS
# datas do melhor par (a aba de SP e de 1 adulto e nao serve para essa conta).
POSICIONAMENTO = {"GRU": "GRU2", "GIG": "GIG2"}
ROTA_EXTRA = {"GRU2": ("BSB", "GRU"), "GIG2": ("BSB", "GIG")}


def rota_de(dest):
    """Chave de rota -> (origem, aeroporto de destino)."""
    if dest in ROTA_EXTRA:
        return ROTA_EXTRA[dest]
    if ":" in dest:
        o, d = dest.split(":", 1)
        return o, d
    return ORIGEM, dest


def adultos_de(dest):
    """So Congonhas (aba SP) e de 1 adulto; todo o resto, 2."""
    return ADULTOS.get(dest, 2)


def janela(dest):
    """(partida_ini, partida_fim, volta_max, dur_min, dur_max) do destino."""
    if dest in FIXOS:
        ida, volta = FIXOS[dest]
        return ida, ida, volta, (volta - ida).days, (volta - ida).days
    if dest in DOMESTICOS:
        ini = agora().date() + timedelta(days=1)
        fim = ini + timedelta(days=ROL_DIAS - 1)
        dmin = 3 if dest in LAZER else ROL_DUR_MIN
        return ini, fim, fim + timedelta(days=ROL_DUR_MAX), dmin, ROL_DUR_MAX
    if dest in LUA_ROTAS or dest in ROTA_EXTRA:
        return LUA_INI, LUA_FIM, LUA_VOLTA_MAX, LUA_DMIN, LUA_DMAX
    return PARTIDA_INI, PARTIDA_FIM, VOLTA_MAX, DUR_MIN, DUR_MAX

# Datas de radar viram indice de dias desde esta base, para compactar o JSON
BASE_DIA = date(2026, 8, 1)

# Quantas buscas completas rotativas por destino sem calendario, por rodada
ROTATIVAS_POR_DESTINO = 6

# ORCAMENTO POR RODADA (01/01/2027). Com os destinos novos de 28/12/2026 a
# rodada passou de ~55 para ~130 chamadas de calendario e o Google respondeu
# com HTTP 429 e recusa (codigo 13) em quase tudo: rodadas de 17 min com 110
# falhas e as rotas novas sem nenhuma leitura. Agora cada rodada le so uma
# fatia de cada fila e o resto espera a vez, em rodizio:
#   - CAL_SEMPRE (Congonhas, viagem a trabalho) inteiro em toda rodada;
#   - CAL_POR_RODADA tarefas (destino, duracao) das outras rotas de calendario;
#   - LUA_POR_RODADA tarefas (rota, trimestre, duracao) das internacionais;
#   - SONDAS_POR_RODADA destinos na sonda de detalhe, alem de SONDA_SEMPRE.
# QUEBRA_CAL recusas seguidas encerram a etapa de calendario da rodada: insistir
# com o Google recusando so prolonga o bloqueio.
CAL_SEMPRE = ("CGH",)
CAL_POR_RODADA = 14
LUA_POR_RODADA = 30
SONDA_SEMPRE = ("CGH",)
SONDAS_POR_RODADA = 4
QUEBRA_CAL = 6
# Quantos pares ja conhecidos como mais baratos re-sondar por destino
MELHORES_POR_DESTINO = 5

TZ_BSB = timezone(timedelta(hours=-3))

DATACENTER = os.environ.get("PASSAGENS_DATACENTER") == "1"

# Rotas que a pagina HTML (segunda porta) nao cobre: sem cache global no
# Google, o SSR vem com ds:1 sem itinerarios. Quando a RPC esta barrada, elas
# ficam para a rodada do Actions em vez de gastar o disjuntor de desafios.
SEM_PAGINA = ("LYS", "GVA")

# Vira True depois de RECUSAS_BARRADA recusas SEGUIDAS da RPC (wrb.fr com
# codigo de erro no lugar do payload, tipicamente [13]). A partir dai a rodada
# nao insiste na RPC: vai direto a pagina HTML. Nao pode ser na primeira: no
# Actions a recusa aparece solta de vez em quando e a RPC volta na chamada
# seguinte (em 26/09/2026 uma recusa isolada desligou meia rodada de CI).
# E no Actions a marca nunca liga: la as recusas vem em rajadas que passam
# (a rodada das 08h49 de 26/09 teve varias e ainda leu Lyon e Genebra; com a
# marca, a das 10h34 parou no meio da Lua de mel). Cada recusa em CI so
# desvia aquela chamada para a pagina.
RECUSAS_BARRADA = 3
RPC_BARRADA = False
_recusas_seguidas = 0

_dec = json.JSONDecoder()


def agora():
    return datetime.now(TZ_BSB)


def hoje_str():
    return agora().strftime("%Y-%m-%d")


def dia_idx(d):
    """date -> indice compacto"""
    return (d - BASE_DIA).days


def log(*a):
    print(*a, flush=True)


def busca_completa(dest, ida, volta, tentativas=None):
    """Uma busca de verdade, pela RPC GetShoppingResults (a mesma do site).

    A pagina HTML so traz itinerarios embutidos quando a rota tem cache; para
    rota fina (LYS, GVA) eles chegam por esta RPC, entao ela e a porta unica.
    Devolve (itinerarios, insights) ou lanca erro.

    itinerarios: lista de dicts {cias, preco, paradas, escalas, dur_min}
    insights: [status, atual, tipico_min, tipico_max] ou None

    tentativas force o numero de tentativas, ignorando o corte de datacenter.
    Serve para a leitura que nao pode faltar (o par unico dos destinos de data
    marcada): ali nao ha outro par para compensar a falha, entao uma tentativa
    so significa uma hora sem ponto.
    """
    orig, iata = rota_de(dest)
    leg = lambda a, b, dt: [[[[a, 0]]], [[[b, 0]]], None, 0, None, None, dt,
                            None, None, None, None, None, None, None, 3]
    spec = [None, None, 1, None, [], 1, [adultos_de(dest), 0, 0, 0], None, None,
            None, None, None, None,
            [leg(orig, iata, ida), leg(iata, orig, volta)],
            None, None, None, 1]
    inner = [[], spec, 0, 0, 0, 1]
    freq = json.dumps([None, json.dumps(inner)])
    tent = tentativas or (1 if DATACENTER else 3)
    if RPC_BARRADA:
        tent = 0          # ja sabemos a resposta; direto a segunda porta
    ultimo = "RPC recusada nesta rodada" if RPC_BARRADA else None
    for i in range(tent):
        try:
            r = rq.post(
                "https://www.google.com/_/FlightsFrontendUi/data/"
                "travel.frontend.flights.FlightsFrontendService/GetShoppingResults",
                params={"hl": "pt-BR", "gl": "BR", "curr": "BRL", "rt": "c"},
                data={"f.req": freq},
                headers={"content-type":
                         "application/x-www-form-urlencoded;charset=UTF-8"},
                impersonate="chrome", timeout=60,
                cookies={"CONSENT": "YES+cb.20240101-00-p0.en+FX+000"})
            if r.status_code != 200:
                ultimo = f"HTTP {r.status_code}"
            else:
                idx = r.text.find('[["wrb.fr"')
                if idx < 0:
                    ultimo = "resposta sem wrb.fr (challenge provavel)"
                else:
                    data, _ = _dec.raw_decode(r.text[idx:])
                    if data[0][2] is None:
                        # Recusa, nao resposta vazia: o erro vem em data[0][5].
                        # E o bloqueio por IP visto em 28/08 e 26/09/2026, que
                        # antes aparecia como TypeError no json.loads.
                        _marca_rpc_barrada(data[0])
                        ultimo = f"RPC recusada (codigo {_codigo_erro(data[0])})"
                        if RPC_BARRADA:
                            break
                        if i < tent - 1:
                            time.sleep(10)
                        continue
                    p = json.loads(data[0][2])
                    its = []
                    for bi in (2, 3):
                        bloco = p[bi] if len(p) > bi else None
                        if not bloco or not isinstance(bloco, list) or not bloco[0]:
                            continue
                        for it in bloco[0]:
                            v = _le_itinerario(it)
                            if v:
                                its.append(v)
                    _rpc_respondeu()
                    if its:
                        return its, _le_insights(p)
                    # rota com data valida nunca vem vazia de verdade
                    ultimo = "0 itinerarios (challenge provavel)"
        except Exception as e:
            ultimo = f"{type(e).__name__}: {e}"
        if i < tent - 1:
            time.sleep(10)
    # Segunda porta: a pagina de resultados, que o Google continua servindo
    # quando barra a RPC (conferido em 26/09/2026: RPC com [13] em todos os
    # perfis de navegador, pagina com os mesmos 8 itinerarios e o mesmo
    # preco). So rende para rota com cache global.
    if rota_de(dest)[1] not in SEM_PAGINA:
        try:
            its, ins = busca_pagina(dest, ida, volta)
            if its:
                return its, ins
            ultimo = f"{ultimo}; pagina sem itinerarios"
        except Exception as e:
            ultimo = f"{ultimo}; pagina: {type(e).__name__}: {e}"
    raise RuntimeError(ultimo or "sem resposta")


def _codigo_erro(bloco):
    try:
        return bloco[5][0]
    except (IndexError, TypeError):
        return "?"


def _rpc_respondeu():
    global _recusas_seguidas
    _recusas_seguidas = 0


def _marca_rpc_barrada(bloco):
    global RPC_BARRADA, _recusas_seguidas
    _recusas_seguidas += 1
    if (not DATACENTER and not RPC_BARRADA
            and _recusas_seguidas >= RECUSAS_BARRADA):
        RPC_BARRADA = True
        log(f"RPC do Google recusada (codigo {_codigo_erro(bloco)}); "
            f"seguindo pela pagina de resultados")


def _pb_varint(n):
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        if not n:
            return out + bytes([b])
        out += bytes([b | 0x80])


def _pb(campo, valor):
    if isinstance(valor, int):
        return _pb_varint(campo << 3) + _pb_varint(valor)
    if isinstance(valor, str):
        valor = valor.encode()
    return _pb_varint(campo << 3 | 2) + _pb_varint(len(valor)) + valor


def tfs(dest, ida, volta):
    """Protobuf da URL de resultados do Google Voos (mesmo formato do link
    "abrir no Google Voos" do template): pernas no campo 3 (data no 2,
    aeroportos em 13/14), um 1 no campo 8 por adulto, economica no 9, ida e
    volta no 19."""
    orig, iata = rota_de(dest)
    perna = lambda d, a, b: _pb(2, d) + _pb(13, _pb(2, a)) + _pb(14, _pb(2, b))
    m = _pb(3, perna(ida, orig, iata)) + _pb(3, perna(volta, iata, orig))
    m += b"".join(_pb(8, 1) for _ in range(adultos_de(dest)))
    m += _pb(9, 1) + _pb(19, 1)
    return base64.urlsafe_b64encode(m).decode().rstrip("=")


def busca_pagina(dest, ida, volta):
    """Busca pela pagina HTML: o bloco ds:1 tem o mesmo formato do payload da
    GetShoppingResults (itinerarios em p[2]/p[3], insights em p[5]), mas traz
    so a primeira pagina de resultados. Devolve (itinerarios, insights)."""
    r = rq.get("https://www.google.com/travel/flights/search",
               params={"tfs": tfs(dest, ida, volta), "hl": "pt-BR",
                       "gl": "BR", "curr": "BRL"},
               impersonate="chrome", timeout=60,
               cookies={"CONSENT": "YES+cb.20240101-00-p0.en+FX+000"})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    m = re.search(r"AF_initDataCallback\(\{key: 'ds:1'", r.text)
    if not m:
        raise RuntimeError("pagina sem ds:1 (challenge provavel)")
    p, _ = _dec.raw_decode(r.text[r.text.find("data:", m.start()) + 5:])
    its = []
    for bi in (2, 3):
        bloco = p[bi] if len(p) > bi else None
        if not bloco or not isinstance(bloco, list) or not bloco[0]:
            continue
        for it in bloco[0]:
            v = _le_itinerario(it)
            if v:
                its.append(v)
    return its, _le_insights(p)


def _le_itinerario(it):
    try:
        info = it[0]
        preco = it[1][0][1]
        if not preco:
            return None
        nomes = info[1] or []
        escalas = [e[1] for e in (info[13] or [])] if len(info) > 13 and info[13] else []
        return {
            "cias": "+".join(nomes),
            "preco": int(preco),
            "paradas": len(escalas),
            "escalas": ",".join(escalas),
            "dur_min": int(info[9]) if info[9] else None,
        }
    except (IndexError, TypeError, KeyError):
        return None


def _le_insights(p):
    """p[5] = [status, [None, atual], ?, ?, [None, tipico_min], [None, tipico_max], ...]

    status observado: 1 baixo, 2 e 3 normal, 4 e 5 alto.
    """
    try:
        s = p[5]
        if not s:
            return None
        atual = s[1][1] if s[1] else None
        tip_min = s[4][1] if len(s) > 4 and s[4] else None
        tip_max = s[5][1] if len(s) > 5 and s[5] else None
        return [s[0], atual, tip_min, tip_max]
    except (IndexError, TypeError):
        return None


def calendario(dest, dur, ini, fim):
    """GetCalendarPicker: menor preco por data de partida, duracao fixa,
    partidas de ini a fim (a RPC devolve a janela inteira pedida; conferido
    com 150 dias em uma chamada em 08/08/2026).

    Devolve lista de (date_ida, date_volta, preco). So rende para rota com
    cache (CAL_DESTINOS). Vazio nao e erro aqui: rota fina legitimamente nao
    tem cache; quem decide se e falha e o chamador, comparando com o
    rendimento esperado.
    """
    # A janela nunca comeca no passado: com a data de referencia vencida a
    # RPC recusa (as janelas fixas de 2027 comecam em 01/01/2027).
    ini = max(ini, agora().date() + timedelta(days=1))
    if ini > fim:
        return []
    ida_ref = min(ini + timedelta(days=14), fim)
    volta_ref = ida_ref + timedelta(days=dur)
    orig, iata = rota_de(dest)
    leg = lambda a, b, dt: [[[[a, 0]]], [[[b, 0]]], None, 0, None, None, dt,
                            None, None, None, None, None, None, None, 3]
    spec = [None, None, 1, None, [], 1, [adultos_de(dest), 0, 0, 0], None, None,
            None, None, None, None,
            [leg(orig, iata, ida_ref.isoformat()),
             leg(iata, orig, volta_ref.isoformat())],
            None, None, None, 1]
    inner = [None, spec, [ini.isoformat(), fim.isoformat()],
             None, [dur, dur]]
    freq = json.dumps([None, json.dumps(inner)])
    if RPC_BARRADA:
        # O calendario nao tem pagina equivalente; sem a RPC, fica para o
        # Actions (ver atualiza.py).
        raise RuntimeError("RPC recusada nesta rodada")
    tent = 1 if DATACENTER else 2
    ultimo = None
    for i in range(tent):
        try:
            r = rq.post(
                "https://www.google.com/_/FlightsFrontendUi/data/"
                "travel.frontend.flights.FlightsFrontendService/GetCalendarPicker",
                params={"hl": "pt-BR", "gl": "BR", "curr": "BRL", "rt": "c"},
                data={"f.req": freq},
                headers={"content-type":
                         "application/x-www-form-urlencoded;charset=UTF-8"},
                impersonate="chrome", timeout=45,
                cookies={"CONSENT": "YES+cb.20240101-00-p0.en+FX+000"})
            if r.status_code != 200:
                ultimo = f"HTTP {r.status_code}"
                continue
            idx = r.text.find('[["wrb.fr"')
            if idx < 0:
                ultimo = "resposta sem wrb.fr"
                continue
            data, _ = _dec.raw_decode(r.text[idx:])
            if data[0][2] is None:
                # Recusa. Nao confundir com a faixa de duracao rejeitada
                # (Lua de mel, [7,12]): aqui a duracao e sempre [dur,dur].
                _marca_rpc_barrada(data[0])
                raise RuntimeError(f"RPC recusada (codigo {_codigo_erro(data[0])})")
            payload = json.loads(data[0][2])
            _rpc_respondeu()
            out = []
            for dia in payload[1] or []:
                if dia[2]:
                    out.append((date.fromisoformat(dia[0]),
                                date.fromisoformat(dia[1]),
                                int(dia[2][0][1])))
            return out
        except Exception as e:
            ultimo = f"{type(e).__name__}: {e}"
            if RPC_BARRADA:
                break
        time.sleep(8)
    raise RuntimeError(ultimo or "sem resposta")


# -------------------------------------------------------------------- historico
def _historico_vazio():
    return {
        "versao": 1,
        "ultima": None,          # instante ISO da ultima coleta OK (arbitragem)
        "rodizio": {},           # posicao do rodizio por destino
        "radar": {},             # "LIS|10" -> {"2027-01-15": [[dia_idx, preco]...]}
        "voos": {},              # "GVA|2027-01-15|2027-01-25" -> [[dia_idx, [[cias, preco, paradas, dur]...]]...]
        "insights": {},          # mesma chave -> [[dia_idx, status, atual, tmin, tmax]...]
        "rodadas": [],           # diagnostico das ultimas rodadas
    }


def carrega():
    """Local x publicado: vale o que tiver a coleta MAIS RECENTE (nao a maior)."""
    local = None
    if os.path.exists(HISTORICO):
        try:
            with open(HISTORICO, encoding="utf-8") as f:
                local = json.load(f)
        except Exception as e:
            log(f"aviso: historico local ilegivel ({e}); ignorando")
    pub = None
    try:
        r = rq.get(PUBLICADO, impersonate="chrome", timeout=30)
        if r.status_code == 200:
            pub = r.json()
    except Exception as e:
        log(f"aviso: historico publicado inacessivel ({e})")
    if local is None and pub is None:
        return _historico_vazio()
    if local is None:
        return pub
    if pub is None:
        return local
    tl = local.get("ultima") or ""
    tp = pub.get("ultima") or ""
    escolhido = pub if tp > tl else local
    log(f"arbitragem: local={tl or '-'} publicado={tp or '-'} -> "
        f"{'publicado' if escolhido is pub else 'local'}")
    return escolhido


def grava(h):
    tmp = HISTORICO + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, HISTORICO)


def _poe_ponto_dia(serie, idx, valor):
    """Um ponto por dia: se o dia ja tem ponto, substitui (ultima leitura vale)."""
    if serie and serie[-1][0] == idx:
        serie[-1] = [idx, valor]
    else:
        serie.append([idx, valor])


def registra_radar(h, dest, dur, ida, preco):
    ch = f"{dest}|{dur}"
    pordata = h["radar"].setdefault(ch, {})
    serie = pordata.setdefault(ida.isoformat(), [])
    _poe_ponto_dia(serie, dia_idx(agora().date()), preco)


def registra_voos(h, dest, ida, volta, its):
    ch = f"{dest}|{ida.isoformat()}|{volta.isoformat()}"
    serie = h["voos"].setdefault(ch, [])
    # por companhia (combinacao), o menor preco do dia
    porcia = {}
    for it in its:
        c = it["cias"]
        if c not in porcia or it["preco"] < porcia[c][1]:
            porcia[c] = [c, it["preco"], it["paradas"], it["dur_min"]]
    resumo = sorted(porcia.values(), key=lambda x: x[1])
    _poe_ponto_dia(serie, dia_idx(agora().date()), resumo)
    # o menor do dia tambem alimenta o radar
    dur = (volta - ida).days
    if resumo:
        registra_radar(h, dest, dur, ida, resumo[0][1])


def registra_intradia(h, dest, preco):
    """Serie intradiaria: menor preco visto na SONDA desta rodada, por destino.

    E ela que permite medir melhor horario e dia da semana de COMPRA: o radar
    guarda so um ponto por dia e joga fora a variacao dentro do dia. A sonda
    reconsulta a cada rodada aproximadamente os mesmos pares (os mais baratos
    conhecidos), entao a serie compara precos do MESMO cesto hora a hora.
    Ponto = [horas desde BASE_DIA em Brasilia, preco]. Limitada aos ultimos
    6000 pontos por destino (uns 8 meses de rodadas horarias).
    """
    agora_ = agora()
    hora_idx = dia_idx(agora_.date()) * 24 + agora_.hour
    serie = h.setdefault("intradia", {}).setdefault(dest, [])
    serie.append([hora_idx, preco])
    if len(serie) > 6000:
        del serie[:len(serie) - 6000]


def registra_insights(h, dest, ida, volta, ins):
    if not ins:
        return
    ch = f"{dest}|{ida.isoformat()}|{volta.isoformat()}"
    serie = h["insights"].setdefault(ch, [])
    _poe_ponto_dia(serie, dia_idx(agora().date()),
                   [ins[0], ins[1], ins[2], ins[3]])


# --------------------------------------------------- conferencia direta (teste)
GOL_SEO_URL = "https://www.voegol.com.br/br/voos/brasilia-para-sao-paulo"


def conferencia_gol(h):
    """Le as tarifas que a PROPRIA GOL anuncia no site dela para BSB<->CGH.

    Fonte: o cache de tarifas (airTRFX/EveryMundo) embutido nas paginas de
    ofertas do voegol.com.br, renderizado no servidor e fora do desafio do
    Akamai; e o mesmo dado "a partir de" que o site mostra ao público, com
    carimbo de "visto ha N horas". Cada pagina traz o par nas duas direcoes.

    Reconhecimento de 09/08/2026: a BUSCA completa (escolhendo datas) da GOL,
    da LATAM e da Azul fica atras do Akamai Bot Manager e nao e viavel por
    rodada automatica; esta e a parte do site da companhia que da para
    conferir de hora em hora. Preco de 1 adulto, SO IDA, por direcao; a soma
    das duas direcoes e comparavel ao radar de Congonhas (1 adulto, ida e
    volta), porque tarifa domestica e vendida por trecho.

    Serie em h["diretas"]["GOL|BSB|CGH"] = [[dia_idx, [data_anunciada,
    preco]], ...], um ponto por dia (ultima leitura do dia vale).
    """
    r = rq.get(GOL_SEO_URL, impersonate="chrome", timeout=45)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        raise RuntimeError("pagina sem __NEXT_DATA__ (mudou o layout?)")
    fares = []

    def acha(o):
        if isinstance(o, dict):
            if o.get("__typename") == "Fare":
                fares.append(o)
            for v in o.values():
                acha(v)
        elif isinstance(o, list):
            for v in o:
                acha(v)

    acha(json.loads(m.group(1)))
    n = 0
    for f in fares:
        o, d = f.get("originAirportCode"), f.get("destinationAirportCode")
        if {o, d} != {"BSB", "CGH"} or f.get("flightType") != "ONE_WAY":
            continue
        preco, ida = f.get("totalPrice"), f.get("departureDate")
        if not preco or not ida:
            continue
        serie = h.setdefault("diretas", {}).setdefault(f"GOL|{o}|{d}", [])
        _poe_ponto_dia(serie, dia_idx(agora().date()), [ida, preco])
        n += 1
    if not n:
        raise RuntimeError("pagina sem tarifa BSB<->CGH (cache da GOL vazio?)")
    return n


def poda_alem_do_horizonte(h):
    """Tira das rotas domesticas datas de ida alem do horizonte rolante.

    Sobra da migracao de 08/08/2026 (as domesticas nasceram com a janela fixa
    de 2027 e mudaram para a rolante no mesmo dia) e defesa contra uma rodada
    concorrente republicar essas chaves. Depois de limpo, nunca dispara:
    o coletor so registra dentro do horizonte. Datas que ficaram para TRAS
    nao sao tocadas; elas sao a historia do painel.
    """
    podadas = 0
    for dest in DOMESTICOS:
        lim = janela(dest)[1].isoformat()
        for ch in [c for c in h.get("radar", {}) if c.split("|")[0] == dest]:
            pordata = h["radar"][ch]
            for ida in [i for i in pordata if i > lim]:
                del pordata[ida]
                podadas += 1
            if not pordata:
                del h["radar"][ch]
        for campo in ("voos", "insights"):
            for ch in [c for c in h.get(campo, {})
                       if c.split("|")[0] == dest and c.split("|")[1] > lim]:
                del h[campo][ch]
                podadas += 1
    if podadas:
        log(f"poda: {podadas} entradas domesticas alem do horizonte")


# ------------------------------------------------------------------ grade/rodizio
def pares_validos():
    """Todos os pares (ida, dur) dentro da janela."""
    pares = []
    d = max(PARTIDA_INI, agora().date() + timedelta(days=1))   # so partidas futuras
    while d <= PARTIDA_FIM:
        for dur in range(DUR_MIN, DUR_MAX + 1):
            if d + timedelta(days=dur) <= VOLTA_MAX:
                pares.append((d, dur))
        d += timedelta(days=1)
    return pares


def ordem_rodizio(pares):
    """Duracao 9-11 primeiro (centro do interesse), depois o resto."""
    centro = [p for p in pares if 9 <= p[1] <= 11]
    resto = [p for p in pares if not (9 <= p[1] <= 11)]
    return centro + resto


def melhores_conhecidos(h, dest, n):
    """Os n pares (ida, volta) mais baratos ja vistos no radar deste destino.

    Ignora partidas que ja passaram: na janela rolante das rotas domesticas o
    radar acumula datas que ficam para tras, e sondar voo de ontem e pedir
    resposta vazia.
    """
    hoje = agora().date()
    vistos = []
    for ch, pordata in h["radar"].items():
        d, dur = ch.split("|")
        if d != dest:
            continue
        for ida_s, serie in pordata.items():
            if serie:
                ida = date.fromisoformat(ida_s)
                if ida <= hoje:
                    continue
                vistos.append((serie[-1][1], ida, ida + timedelta(days=int(dur))))
    vistos.sort()
    out, ja = [], set()
    for preco, ida, volta in vistos:
        chave = (ida, volta)
        if chave not in ja:
            ja.add(chave)
            out.append((ida, volta))
        if len(out) >= n:
            break
    return out


def melhores_do_grupo(h, dests, n):
    """Os n pares mais baratos entre TODAS as rotas do grupo.

    Como melhores_conhecidos, mas devolvendo (rota, ida, volta): na aba de
    caca a oportunidade a pergunta nao e "qual a melhor data deste destino",
    e "qual a melhor oferta do grupo inteiro".
    """
    hoje = agora().date()
    dset = set(dests)
    vistos = []
    for ch, pordata in h["radar"].items():
        d, dur = ch.rsplit("|", 1)
        if d not in dset:
            continue
        for ida_s, serie in pordata.items():
            if serie:
                ida = date.fromisoformat(ida_s)
                if ida <= hoje:
                    continue
                vistos.append((serie[-1][1], d, ida,
                               ida + timedelta(days=int(dur))))
    vistos.sort(key=lambda x: x[0])
    out, ja = [], set()
    for preco, d, ida, volta in vistos:
        k = (d, ida, volta)
        if k not in ja:
            ja.add(k)
            out.append((d, ida, volta))
        if len(out) >= n:
            break
    return out


# ----------------------------------------------------------------------- rodada
def rodada():
    h = carrega()
    poda_alem_do_horizonte(h)
    inicio = agora()
    ok, falhas = {}, {}
    fonte = "actions" if os.environ.get("GITHUB_ACTIONS") else "mac"

    # 1) Radar pelo calendario, com orcamento por rodada (ver CAL_POR_RODADA):
    # Congonhas inteiro, mais uma fatia em rodizio das outras rotas.
    def _le_calendario(cdest, dur):
        ini, fim, vmax, _, _ = janela(cdest)
        dias = calendario(cdest, dur, ini, fim)
        uteis = 0
        for ida, volta, preco in dias:
            if ini <= ida <= fim and volta <= vmax:
                registra_radar(h, cdest, dur, ida, preco)
                uteis += 1
        return uteis

    sempre = [(d, dur) for d in CAL_SEMPRE
              for dur in range(janela(d)[3], janela(d)[4] + 1)]
    rot = [(d, dur) for d in CAL_DESTINOS if d not in CAL_SEMPRE
           for dur in range(janela(d)[3], janela(d)[4] + 1)]
    pos_cal = h["rodizio"].get("cal", 0)
    fila = sempre + [rot[(pos_cal + i) % len(rot)]
                     for i in range(min(CAL_POR_RODADA, len(rot)))]
    recusas, feitos_rot = 0, 0
    for n_t, (cdest, dur) in enumerate(fila):
        if recusas >= QUEBRA_CAL:
            log(f"calendario: {recusas} recusas seguidas; o resto fica para a proxima rodada")
            break
        try:
            uteis = _le_calendario(cdest, dur)
            recusas = 0
            if uteis:
                ok[f"calendario {cdest}"] = ok.get(f"calendario {cdest}", 0) + uteis
            log(f"calendario {cdest} dur={dur}: {uteis} datas")
        except Exception as e:
            falhas[f"calendario {cdest} {dur}"] = str(e)[:200]
            recusas += 1
            log(f"FALHA calendario {cdest} dur={dur}: {e}")
        if n_t >= len(sempre):
            feitos_rot += 1
        time.sleep(3 + random.random() * 2)
    h["rodizio"]["cal"] = (pos_cal + feitos_rot) % len(rot)

    # 1b) Conferencia direta no site da GOL (BSB<->CGH), mesma frequencia
    try:
        ok["conferencia GOL"] = conferencia_gol(h)
        log(f"conferencia GOL: {ok['conferencia GOL']} direcoes")
    except Exception as e:
        falhas["conferencia GOL"] = str(e)[:200]
        log(f"FALHA conferencia GOL: {e}")

    # 1c) Destinos de data marcada: uma busca completa no par unico, por rodada.
    # Vem antes das rotativas de proposito: e uma requisicao so, e a viagem que
    # ja tem data nao pode ficar sem leitura porque o rodizio da Europa gastou
    # a rodada ou tomou desafio.
    for fdest in sorted(FIXOS):
        fida, fvolta = FIXOS[fdest]
        try:
            # 3 tentativas mesmo no Actions: e uma requisicao por rodada e a
            # resposta vazia do Google e frequente (medida em 18/08/2026,
            # falhou na primeira rodada em CI). Com par unico, falhar aqui e
            # ficar sem nenhum ponto na hora.
            its, ins = busca_completa(fdest, fida.isoformat(),
                                      fvolta.isoformat(), tentativas=3)
            registra_voos(h, fdest, fida, fvolta, its)
            registra_insights(h, fdest, fida, fvolta, ins)
            menor = min(x["preco"] for x in its)
            registra_intradia(h, fdest, menor)
            ok[f"fixo {fdest}"] = len(its)
            log(f"fixo {fdest} {fida} a {fvolta}: {len(its)} itinerarios, "
                f"menor R$ {menor}")
        except Exception as e:
            falhas[f"fixo {fdest}"] = str(e)[:200]
            log(f"FALHA fixo {fdest} {fida}: {e}")
        time.sleep(3 + random.random() * 3)

    # 1d) Radar das rotas internacionais de varias origens (chave "lua", do
    # tempo em que eram a aba Lua de mel). A RPC rejeita faixa de duracao,
    # entao a grade e de tarefas (rota, trimestre, duracao); cada rodada le
    # LUA_POR_RODADA delas em rodizio. A ordem percorre todas as rotas dentro
    # de cada fatia, para toda rota nova ganhar uma leitura nas primeiras
    # rodadas. Trimestre que ja passou inteiro sai da fila.
    amanha = agora().date() + timedelta(days=1)
    tarefas_lua = [(rkey, w, dur)
                   for w in range(len(LUA_JANELAS)) if LUA_JANELAS[w][1] >= amanha
                   for dur in range(LUA_DMIN, LUA_DMAX + 1)
                   for rkey in LUA_ROTAS]
    pos_lua = h["rodizio"].get("lua2", 0)
    total_lua, feitos_lua = 0, 0
    for i in range(min(LUA_POR_RODADA, len(tarefas_lua))):
        if RPC_BARRADA or recusas >= QUEBRA_CAL:
            log("lua: calendario recusado; o resto fica para a proxima rodada")
            break
        rkey, wi, ldur = tarefas_lua[(pos_lua + i) % len(tarefas_lua)]
        lini, lfim = LUA_JANELAS[wi]
        try:
            dias = calendario(rkey, ldur, lini, lfim)
            recusas = 0
            for ida, volta, preco in dias:
                if volta <= LUA_VOLTA_MAX:
                    registra_radar(h, rkey, ldur, ida, preco)
                    total_lua += 1
        except Exception as e:
            falhas[f"lua {rkey} {wi} {ldur}"] = str(e)[:200]
            recusas += 1
        feitos_lua += 1
        time.sleep(2.5 + random.random() * 2)
    if tarefas_lua:
        h["rodizio"]["lua2"] = (pos_lua + feitos_lua) % len(tarefas_lua)
    log(f"lua: {feitos_lua} tarefas, {total_lua} datas")
    if total_lua:
        ok["lua radar"] = total_lua

    # 2) Radar rotativo por busca completa: destinos sem cache de calendario
    pares = ordem_rodizio(pares_validos())
    desafios_seguidos = 0
    for dest in ROTATIVOS:
        if not pares:
            break             # a janela da viagem ja passou inteira
        if RPC_BARRADA and dest in SEM_PAGINA:
            log(f"busca {dest}: RPC recusada e rota sem pagina; fica para o Actions")
            continue
        pos = h["rodizio"].get(dest, 0)
        feitos = 0
        for i in range(ROTATIVAS_POR_DESTINO):
            ida, dur = pares[(pos + i) % len(pares)]
            volta = ida + timedelta(days=dur)
            try:
                its, ins = busca_completa(dest, ida.isoformat(), volta.isoformat())
                registra_voos(h, dest, ida, volta, its)
                registra_insights(h, dest, ida, volta, ins)
                feitos += 1
                desafios_seguidos = 0
                log(f"busca {dest} {ida} +{dur}d: {len(its)} itinerarios, "
                    f"menor R$ {min(x['preco'] for x in its)}")
            except Exception as e:
                falhas[f"busca {dest} {ida}"] = str(e)[:200]
                desafios_seguidos += 1
                log(f"FALHA busca {dest} {ida}: {e}")
                if desafios_seguidos >= 3:
                    log("3 desafios seguidos; interrompendo as buscas da rodada")
                    break
            time.sleep(3 + random.random() * 3)
        h["rodizio"][dest] = (pos + feitos) % len(pares)
        if feitos:
            ok[f"rotativas {dest}"] = feitos
        if desafios_seguidos >= 3:
            break

    # 3) Sonda dos pares mais baratos ja conhecidos (todos os destinos)
    if desafios_seguidos < 3:
        outros = [d for d in DESTINOS if d not in SONDA_SEMPRE and d not in FIXOS]
        pos_s = h["rodizio"].get("sonda", 0)
        escolhidos = list(SONDA_SEMPRE) + [outros[(pos_s + i) % len(outros)]
                                           for i in range(min(SONDAS_POR_RODADA, len(outros)))]
        h["rodizio"]["sonda"] = (pos_s + SONDAS_POR_RODADA) % len(outros)
        for dest in escolhidos:
            if dest in FIXOS:
                continue          # par unico, ja lido inteiro no passo 1c
            if RPC_BARRADA and dest in SEM_PAGINA:
                continue          # sem RPC nao ha porta para esta rota
            n = MELHORES_POR_DESTINO if dest in SONDA_SEMPRE else 3
            sondados = 0
            melhor_da_sonda = None
            for ida, volta in melhores_conhecidos(h, dest, n):
                try:
                    its, ins = busca_completa(dest, ida.isoformat(), volta.isoformat())
                    registra_voos(h, dest, ida, volta, its)
                    registra_insights(h, dest, ida, volta, ins)
                    menor = min(x["preco"] for x in its)
                    if melhor_da_sonda is None or menor < melhor_da_sonda:
                        melhor_da_sonda = menor
                    sondados += 1
                    desafios_seguidos = 0
                except Exception as e:
                    falhas[f"sonda {dest} {ida}"] = str(e)[:200]
                    desafios_seguidos += 1
                    if desafios_seguidos >= 3:
                        break
                time.sleep(3 + random.random() * 3)
            if sondados:
                ok[f"sonda {dest}"] = sondados
                registra_intradia(h, dest, melhor_da_sonda)
            log(f"sonda {dest}: {sondados} pares")
            if desafios_seguidos >= 3:
                break

    # 3b) Sonda da Lua de mel: os 6 pares mais baratos do grupo inteiro, com
    # detalhe por companhia e insights; quando a oferta sai de GRU ou GIG,
    # sonda tambem o posicionamento BSB<->hub (2 adultos) nas MESMAS datas,
    # porque o custo real do usuario inclui chegar la.
    if desafios_seguidos < 3:
        melhor_lua, sondados_lua = None, 0
        pos_feitos = set()
        for rkey, ida, volta in melhores_do_grupo(h, LUA_ROTAS, 6):
            try:
                its, ins = busca_completa(rkey, ida.isoformat(), volta.isoformat())
                registra_voos(h, rkey, ida, volta, its)
                registra_insights(h, rkey, ida, volta, ins)
                menor = min(x["preco"] for x in its)
                if melhor_lua is None or menor < melhor_lua:
                    melhor_lua = menor
                sondados_lua += 1
                desafios_seguidos = 0
                pkey = POSICIONAMENTO.get(rota_de(rkey)[0])
                if pkey and (pkey, ida, volta) not in pos_feitos:
                    pos_feitos.add((pkey, ida, volta))
                    time.sleep(2 + random.random() * 2)
                    try:
                        pits, _ = busca_completa(pkey, ida.isoformat(),
                                                 volta.isoformat())
                        registra_voos(h, pkey, ida, volta, pits)
                    except Exception as e:
                        falhas[f"posicionamento {pkey} {ida}"] = str(e)[:200]
            except Exception as e:
                falhas[f"lua sonda {rkey} {ida}"] = str(e)[:200]
                desafios_seguidos += 1
                if desafios_seguidos >= 3:
                    break
            time.sleep(3 + random.random() * 3)
        if sondados_lua:
            ok["lua sonda"] = sondados_lua
            registra_intradia(h, "LUA", melhor_lua)
        log(f"lua sonda: {sondados_lua} pares, {len(pos_feitos)} posicionamentos")

    # So carimba "ultima" se alguma coisa entrou; rodada 100% vazia nao
    # pode ganhar a arbitragem de ninguem.
    if ok:
        h["ultima"] = inicio.isoformat(timespec="seconds")
    h["rodadas"].append({
        "quando": inicio.isoformat(timespec="seconds"),
        "fonte": fonte,
        "ok": ok,
        "falhas": falhas,
        "rpc_barrada": RPC_BARRADA,
        "dur_s": int((agora() - inicio).total_seconds()),
    })
    h["rodadas"] = h["rodadas"][-200:]
    grava(h)

    log(f"\nrodada {fonte}: {sum(ok.values())} coletas ok, {len(falhas)} falhas, "
        f"{int((agora() - inicio).total_seconds())}s")
    if not ok:
        log("RODADA VAZIA: nenhuma fonte rendeu; ver falhas acima")
        return False
    return True


if __name__ == "__main__":
    sucesso = rodada()
    sys.exit(0 if sucesso else 1)
