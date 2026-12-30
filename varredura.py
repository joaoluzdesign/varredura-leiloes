"""Varredura de leilões infrutíferos em São Paulo.

Lê sites de leiloeiros, separa lotes de SP que passaram por praça(s) sem
receber lance e gera saida/relatorio.html e saida/leiloes.csv.
Uso: python varredura.py [--sem-abrir]
"""
import concurrent.futures as cf
import csv, gzip, html, json, os, re, sys, time, urllib.error, urllib.request, webbrowser
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
SAIDA = BASE / "saida"
ESTADO = SAIDA / "historico.json"
AGORA = datetime.now()
UA = "Mozilla/5.0 varredura-leiloes/1.0"
PARALELO = 6  # por site; não aumente, para não sobrecarregar os leiloeiros

INFRUTIFERO = "Infrutífero"
VENDA_DIRETA = "Infrutífero, em venda direta"
PARCIAL = "Praça anterior infrutífera"
PROVAVEL = "Provável infrutífero"


# ---------- utilidades ----------
def baixar(url, dados=None, tentativas=3):
    h = {"User-Agent": UA, "Accept-Encoding": "gzip"}
    if dados is not None:
        dados = json.dumps(dados).encode()
        h.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    for n in range(tentativas):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, dados, h), timeout=40) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return b.decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404) or n == tentativas - 1:
                raise
        except Exception:
            if n == tentativas - 1:
                raise
        time.sleep(2 * (n + 1))


def limpo(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def achar(padrao, s, padrao_vazio=""):
    m = re.search(padrao, s, re.S)
    return limpo(m.group(1)) if m else padrao_vazio


def reais(s):
    m = re.search(r"[\d.]+,\d{2}", s or "")
    return float(m.group(0).replace(".", "").replace(",", ".")) if m else None


def numero(v):
    return float(v) if v not in (None, "") else None


def data(s):
    m = re.search(r"(\d\d)/(\d\d)/(\d{4})\D+(\d\d)[:h](\d\d)", s or "")
    if not m:
        return None
    d, me, a, h, mi = map(int, m.groups())
    return datetime(a, me, d, h, mi)


def ano_modelo(titulo, descricao=""):
    """Ano-modelo do veículo, ou None. Em '2009/2010' vale o segundo."""
    limite = AGORA.year + 1
    ok = lambda a: 1950 <= a <= limite
    t = re.sub(r"(?i)\b(peugeot|pegeout|i)?[ /]*(2008|3008)\b(?=.*\b(19|20)\d\d\b|.*\b\d\d/\d\d\b)", " ", titulo)
    d = descricao
    for txt, livre in ((t, True), (d, False)):
        for m in re.finditer(r"\b((?:19|20)\d\d)\s*(?:[/\-–]+|\be\b)?\s*(?:modelo\s*)?((?:19|20)\d\d)\b", txt):
            a, b = int(m[1]), int(m[2])
            if ok(a) and ok(b) and 0 <= b - a <= 1:
                return b
        for m in re.finditer(r"(?<![\d/.])(\d\d)/(\d\d)(?![\d/])", txt):
            a, b = (int(x) + (2000 if int(x) <= limite % 100 else 1900) for x in m.groups())
            if 0 <= b - a <= 1:
                return b
        if livre and (m := re.search(r"\b((?:19|20)\d\d)/((?:19|20)\d\d)\b", txt)) and ok(int(m[2])):
            return int(m[2])  # par incoerente no anúncio (ex.: 1990/1997)
        anos = [int(x) for x in re.findall(r"(?i)\b(?:ano|modelo|fab\w*)\b[^\d]{0,25}((?:19|20)\d\d)\b", txt)]
        if livre:
            anos = anos or [int(x) for x in re.findall(r"(?<![\d./-])((?:19|20)\d\d)(?![\d./])", txt)]
        anos = [a for a in anos if ok(a)]
        if anos:
            return max(anos[:2])
    return None


PICAPES = r"\b(s-?10|frontier|hilux|ranger|amarok|l-?200|triton|strada|saveiro|montana|toro|oroch|courier|dakota|f-?250|maverick|rampage)\b"


def ajustar_categoria(cat, titulo):
    """Os sites classificam picapes e empilhadeiras de jeitos diferentes; unifica."""
    t = titulo.lower()
    if re.search(r"empilhadeira|paleteira|\btrator\b", t):
        return "Outros veículos"
    if cat in ("Caminhões e ônibus", "Outros veículos") and re.search(PICAPES, t):
        return "Carros"
    return cat


def alertas(texto):
    t = texto.lower()
    regras = (("sucata", r"\bsucata"), ("direitos", r"\bdireitos (sobre|aquisitivos|do|da|que)|\| ?direitos\b"),
              ("parte ideal", r"parte ideal|fração ideal|\b50% d[eoa]\b.{0,20}(ve[ií]culo|im[oó]vel)"),
              ("sinistro", r"\bsinistr|m[eé]dia monta|grande monta"))
    return [n for n, p in regras if re.search(p, t)]


def lote(fonte, id_, titulo, categoria, cidade, url, pracas, lances, *, descricao="", encerrado=False,
         venda_direta=False, propostas=0, avaliacao=None, minimo=None, leiloeiro=""):
    """pracas: lista de (rótulo, encerramento, valor). Devolve dict já classificado."""
    categoria = ajustar_categoria(categoria, titulo)
    pracas = [p for p in pracas if p[1]]
    passadas = [p for p in pracas if p[1] < AGORA]
    futuras = sorted((p for p in pracas if p[1] >= AGORA), key=lambda p: p[1])
    situacao = None
    if lances == 0 and passadas:
        if futuras or venda_direta:
            situacao = VENDA_DIRETA if venda_direta else PARCIAL
        else:
            situacao = INFRUTIFERO
    prox = futuras[0] if futuras else None
    ultima = max((p[1] for p in pracas), default=None)
    return dict(
        id=f"{fonte}:{id_}", fonte=fonte, titulo=titulo, categoria=categoria, cidade=cidade, url=url,
        ano=ano_modelo(titulo, descricao) if categoria in ("Carros", "Motos", "Caminhões e ônibus", "Outros veículos") else None,
        situacao=situacao, lances=lances, propostas=propostas, sem_lance_em=len(passadas), total_pracas=len(pracas),
        ultima_falha=max(p[1] for p in passadas).isoformat() if passadas else None,
        proxima=prox[1].isoformat() if prox else None,
        fim=ultima.isoformat() if ultima else None,
        minimo=(prox[2] if prox and prox[2] else None) or minimo or (pracas[-1][2] if pracas else None),
        avaliacao=avaliacao or (pracas[0][2] if pracas else None),
        alertas=alertas(titulo + " | " + descricao), leiloeiro=leiloeiro or fonte)


def categoria_de(texto):
    t = texto.lower()
    for nome, p in (("Carros", r"carro|autom[oó]ve"), ("Motos", r"\bmoto"), ("Caminhões e ônibus", r"caminh|[oô]nibus|pesados"),
                    ("Imóveis", r"im[oó]ve|apartamento|casa|terreno|rura|fazenda|s[ií]tio|garagem|comercia|industriais|loja|galp"),
                    ("Outros veículos", r"ve[ií]culo|embarca|barco|aeronave|trator|n[aá]utic")):
        if re.search(p, t):
            return nome
    return "Outros"


def paginas(url, achar_ultima):
    """Baixa a página 1, descobre o total e baixa o resto."""
    primeira = baixar(url)
    total = achar_ultima(primeira)
    with cf.ThreadPoolExecutor(4) as ex:
        return [primeira, *ex.map(lambda n: baixar(f"{url}?pagina={n}"), range(2, total + 1))]


def ultima_pagina(h):
    return max([1, *map(int, re.findall(r"[?&;]pagina=(\d+)", h))])


# ---------- fontes ----------
def mega():
    out = []
    for h in paginas("https://www.megaleiloes.com.br/sp", ultima_pagina):
        for c in re.split(r'(?=<div class="[^"]*" data-key="\d+")', h)[1:]:
            url = html.unescape(achar(r'class="card-title" href="([^"?]+)', c))
            pr = [(limpo(r), data(d), reais(v)) for r, d, v in re.findall(
                r'instance-date">\s*<b>(.*?)</b>(.*?)</span>\s*<span class="card-instance-value">(.*?)</span>', c, re.S)]
            out.append(lote("Mega Leilões", achar(r'data-key="(\d+)"', c), achar(r'class="card-title"[^>]*>(.*?)</a>', c),
                            categoria_de(url.split("megaleiloes.com.br")[-1].split("/sp/")[0]),
                            achar(r'class="card-locality"[^>]*>(.*?)</a>', c), url, pr,
                            int(achar(r'fa-legal"></i>\s*(\d+)', c, "-1"))))
    return out


def grupo_lance():
    out = []
    for h in paginas("https://www.grupolance.com.br/sp", ultima_pagina):
        for c in re.split(r'(?=<div class="card-item[^"]*" data-key="\d+")', h)[1:]:
            url = html.unescape(achar(r'class="card-title" href="([^"]+)"', c))
            pr = []
            for r, ol in re.findall(r'card-instance-label">(.*?)</div>\s*<ol[^>]*>(.*?)</ol>', c, re.S):
                li = re.findall(r"<li[^>]*>(.*?)</li>", ol, re.S)
                ds = [data(x) for x in li if data(x)]
                if ds:
                    pr.append((limpo(r), ds[-1], reais(limpo(li[-1]))))
            partes = url.strip("/").split("/")
            out.append(lote("Grupo Lance", achar(r'data-key="(\d+)"', c), achar(r'class="card-title"[^>]*>(.*?)</a>', c),
                            categoria_de(" ".join(partes[2:4])), achar(r'class="card-locality"[^>]*>(.*?)</a>', c),
                            "https://www.grupolance.com.br" + url if url.startswith("/") else url, pr,
                            int(achar(r'title="Lances"></i>\s*(\d+)', c, "-1"))))
    return out


def d1lance():
    out, vistos = [], set()
    raiz = "https://d1lance.com.br/navegar-pelo-mapa"
    for status in ("ENCERRADO", "RECEBENDO_PROPOSTAS", ""):
        origem = f"{raiz}?status={status}" if status else raiz
        for c in re.split(r'(?=<a\s[^>]*data-loteid="\d+" class="link_para_detalhes_lote)', baixar(origem))[1:]:
            id_ = achar(r'data-loteid="(\d+)"', c)
            lugar = achar(r"<h3[^>]*>(.*?)</h3>", c)
            if id_ in vistos or not lugar.endswith("/SP"):
                continue
            vistos.add(id_)
            c = re.sub(r"<svg.*?</svg>|<!--.*?-->", "", c, flags=re.S)
            # cada bloco "Nº Leilão" traz preço, início e fim
            pr = []
            blocos = re.split(r"<strong[^>]*>\s*((?:\d+º )?(?:Leilão|Praça)[^<]*)</strong>", c)
            for r, b in zip(blocos[1::2], blocos[2::2]):
                ds = re.findall(r"\d\d/\d\d/\d{4}\s+\d\dh\d\d", b)
                if ds:
                    pr.append((limpo(r), data(ds[min(1, len(ds) - 1)]), reais(b)))
            cat = categoria_de(achar(r'loading="lazy">\s*<span>(.*?)</span>', c))
            nome = achar(r"</h3>\s*<span[^>]*>(.*?)</span>", c)
            out.append(lote("D1Lance", id_, f"{nome} ({lugar})" if cat == "Imóveis" else nome or lugar, cat,
                            lugar.split(" - ")[-1], origem if status == "ENCERRADO" else achar(r'href="([^"]+)"', c), pr,
                            int(achar(r'class="quantidade_de_lances_lote"[^>]*>\s*(\d+)', c, "-1")),
                            propostas=int(achar(r'title="Propostas">\s*<span>(\d+)', c, "0")),
                            venda_direta=status == "RECEBENDO_PROPOSTAS",
                            descricao=achar(r"(J\d+ - Lote \d+)", c)))
    return out


LJ = "https://www.leiloesjudiciais.com.br"


def leiloes_judiciais():
    """robots.txt veta paginação e libera sitemap + API pública; usamos só esses dois."""
    por_leilao = {i: set() for i in re.findall(r"/leilao/(\d+)<", baixar(LJ + "/sitemap/leiloes.xml"))}
    for l, i in re.findall(r"/lote/(\d+)/(\d+)<", baixar(LJ + "/sitemap/lotes.xml")):
        por_leilao.setdefault(l, set()).add(i)

    falhas = []
    arq = SAIDA / "agendas.json"  # as datas quase não mudam: relê cada leilão a cada 3 dias
    guardado = json.loads(arq.read_text("utf-8")) if arq.exists() else {}
    novo_cache = {}

    def agenda(l):
        c = guardado.get(l)
        if c and time.time() - c["lido"] < 3 * 86400:
            novo_cache[l] = c
            por_leilao[l] |= set(c["lotes"])
            return l, [(r, datetime.fromisoformat(d), None) for r, d in c["pracas"]]
        try:
            h = baixar(f"{LJ}/leilao/{l}")
        except Exception:
            falhas.append(l)
            return l, []
        por_leilao[l] |= set(re.findall(rf"/lote/{l}/(\d+)", h))
        h = re.sub(r"<(script|style|svg).*?</\1>", "", h, flags=re.S)
        datas = [limpo(x) for x in re.findall(r'<div class="rotulo-data-hora[^"]*".*?</div>', h, re.S)]
        pr = [(x.split(" - ")[0], data(x), None) for x in datas if data(x) and "nício" not in x and "bertura" not in x]
        novo_cache[l] = {"lido": time.time(), "lotes": sorted(por_leilao[l]), "pracas": [(r, d.isoformat()) for r, d, _ in pr]}
        return l, pr

    def detalhe(par):
        l, i = par
        corpo = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "get_leilao_details", "arguments": {"leilaoId": i}}}
        try:
            r = json.loads(baixar(LJ + "/api/mcp/messages", corpo))
            return l, json.loads(r["result"]["content"][0]["text"]).get("details") or {}
        except Exception:
            falhas.append(i)
            return l, {}

    out = []
    with cf.ThreadPoolExecutor(PARALELO) as ex:
        agendas = dict(ex.map(agenda, por_leilao))
        arq.write_text(json.dumps(novo_cache), "utf-8")
        alvo = [(l, i) for l, pr in agendas.items() if any(p[1] and p[1] < AGORA for p in pr) for i in por_leilao[l]]
        for l, d in ex.map(detalhe, alvo):
            if d.get("nm_estado") != "SP" or re.search(r"(?i)suspens|cancel|arremat|vendid|retirad", d.get("nm_statuslote") or ""):
                continue
            pr = agendas[l]
            leiloes = [p for p in pr if "iclo" not in p[0]]
            # "Ciclo" é a venda direta/alienação particular que vem depois das praças
            direta = len(leiloes) < len(pr) and all(p[1] < AGORA for p in leiloes if p[1])
            seg, sub = d.get("nm_segmento") or "", d.get("nm_subcategoria") or ""
            cat = categoria_de(sub)
            cat = categoria_de(seg) if cat == "Outros" or (cat == "Imóveis" and "ve" in seg.lower()[:2]) else cat
            out.append(lote("Leilões Judiciais", d["lote_id"], limpo(d["nm_titulo_lote"]), cat,
                            f"{d['nm_cidade']}, SP", f"{LJ}/lote/{l}/{d['lote_id']}", pr,
                            (d.get("nu_qtdelances") or 0) or int(bool(d.get("vl_lance"))),
                            descricao=limpo(d.get("nm_descricao")), venda_direta=direta,
                            avaliacao=numero(d.get("vl_lanceminimo")), minimo=numero(d.get("vl_lanceinicial")),
                            leiloeiro=limpo(d.get("nm_leiloeiro"))))
    if falhas:
        print(f"  aviso: {len(falhas)} páginas do Leilões Judiciais não responderam")
    if len(falhas) > len(por_leilao) * 0.1:
        raise RuntimeError("muitas falhas de leitura")
    return out


FONTES = {"Mega Leilões": mega, "Grupo Lance": grupo_lance, "D1Lance": d1lance, "Leilões Judiciais": leiloes_judiciais}


def completar_anos(lotes):
    """Carro sem ano no título: procura na descrição da página do lote."""
    def um(x):
        try:
            h = re.sub(r"<(script|style).*?</\1>", "", baixar(x["url"]), flags=re.S)
        except Exception:
            return
        m = re.search(r"(?i)\bano\b[^\d]{0,40}((?:19|20)?\d\d(?:\s*/\s*(?:19|20)?\d\d)?)\b", limpo(h))
        if m:
            x["ano"] = ano_modelo("ano " + m[1].replace(" ", ""))
        x["alertas"] = sorted(set(x["alertas"]) | ({"sucata"} if re.search(r"(?i)estado de sucata|como sucata", h) else set()))
    alvo = [x for x in lotes if x["situacao"] and x["categoria"] == "Carros" and not x["ano"] and "?status=" not in x["url"]]
    with cf.ThreadPoolExecutor(3) as ex:
        list(ex.map(um, alvo))


# ---------- histórico, saída ----------
def cruzar_historico(lotes, ok):
    """Marca novidades e recupera lotes que saíram do ar depois do fim, sem lance visto."""
    antes = json.loads(ESTADO.read_text("utf-8")) if ESTADO.exists() else {}
    hoje = AGORA.isoformat(timespec="minutes")
    novo = {}
    for x in lotes:
        a = antes.get(x["id"], {})
        falhou = (a.get("falhou") or hoje) if x["situacao"] else None
        x["novo"] = bool(antes) and falhou == hoje
        novo[x["id"]] = {"falhou": falhou, "visto": hoje, "lote": x}
    sumidos = []
    for id_, a in antes.items():
        if id_ in novo:
            continue
        x = a["lote"]
        if x["fonte"] not in ok:
            novo[id_] = a  # fonte fora do ar: mantém como estava
            if x["situacao"]:
                sumidos.append({**x, "novo": False})
        elif x["lances"] == 0 and x["fim"] and x["fim"] < hoje:
            novidade = x["situacao"] not in (PROVAVEL, INFRUTIFERO)
            y = {**x, "novo": novidade, "situacao": x["situacao"] if not novidade else PROVAVEL,
                 "proxima": None, "sem_lance_em": x["total_pracas"], "ultima_falha": x["fim"]}
            novo[id_] = {**a, "lote": y}
            sumidos.append(y)
    ESTADO.write_text(json.dumps(novo, ensure_ascii=False), "utf-8")
    return [x for x in lotes if x["situacao"]] + sumidos


def salvar(lotes, resumo):
    lotes.sort(key=lambda x: (x["categoria"] != "Carros", x["ano"] is None, -(x["ano"] or 0), x["titulo"]))
    cols = ["situacao", "categoria", "titulo", "ano", "cidade", "avaliacao", "minimo", "sem_lance_em", "total_pracas",
            "ultima_falha", "proxima", "propostas", "alertas", "leiloeiro", "fonte", "url", "novo"]
    with open(SAIDA / "leiloes.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(cols)
        for x in lotes:
            linha = []
            for c in cols:
                v = x[c]
                if isinstance(v, float):
                    v = f"{v:.2f}".replace(".", ",")
                elif c in ("ultima_falha", "proxima") and v:
                    v = datetime.fromisoformat(v).strftime("%d/%m/%Y %H:%M")
                elif isinstance(v, list):
                    v = ", ".join(v)
                elif isinstance(v, bool):
                    v = "sim" if v else ""
                elif isinstance(v, str) and v[:1] in "=+-@":
                    v = "'" + v  # impede que o Excel leia texto de site como fórmula
                linha.append("" if v is None else v)
            w.writerow(linha)
    dados = json.dumps({"lotes": lotes, "resumo": resumo, "em": AGORA.strftime("%d/%m/%Y às %H:%M")}, ensure_ascii=False)
    modelo = (BASE / "modelo.html").read_text("utf-8")
    (SAIDA / "relatorio.html").write_text(modelo.replace("/*DADOS*/null", dados.replace("<", "\\u003c")), "utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    SAIDA.mkdir(exist_ok=True)
    lotes, resumo = [], []
    print("Varrendo leiloeiros, leva alguns minutos...", flush=True)
    with cf.ThreadPoolExecutor(len(FONTES)) as ex:
        tarefas = {ex.submit(f): n for n, f in FONTES.items()}
        for t in cf.as_completed(tarefas):
            n = tarefas[t]
            try:
                r = t.result()
                if not r:
                    raise RuntimeError("nenhum lote lido; o site pode ter mudado")
                lotes += r
                resumo.append({"fonte": n, "ok": True, "lidos": len(r), "achados": sum(bool(x["situacao"]) for x in r)})
                print(f"  {n}: {len(r)} lotes de SP lidos, {resumo[-1]['achados']} sem lance", flush=True)
            except Exception as e:
                resumo.append({"fonte": n, "ok": False, "erro": str(e)})
                print(f"  {n}: FALHOU ({e})", flush=True)
                if os.environ.get("GITHUB_ACTIONS"):
                    print(f"::warning::{n} falhou nesta varredura: {e}", flush=True)
    completar_anos(lotes)
    achados = cruzar_historico(lotes, {r["fonte"] for r in resumo if r["ok"]})
    salvar(achados, sorted(resumo, key=lambda r: r["fonte"]))
    carros = [x for x in achados if x["categoria"] == "Carros" and (x["ano"] or 0) >= 2000]
    print(f"\n{len(achados)} lotes infrutíferos, {len(carros)} são carros 2000+.\nRelatório: {SAIDA / 'relatorio.html'}")
    if "--sem-abrir" not in sys.argv:
        webbrowser.open((SAIDA / "relatorio.html").as_uri())
    return 0 if any(r["ok"] for r in resumo) else 1


if __name__ == "__main__":
    sys.exit(main())
