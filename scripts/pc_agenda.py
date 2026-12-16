#!/usr/bin/env python3
"""Liga o PC antes do trabalho do Estúdio e desliga depois (só se foi o alarme que ligou).

Uso (como root, por systemd):
  arma          calcula o próximo horário de trabalho e programa o alarme do RTC (acorda o PC desligado)
  boot          no boot: marca se foi o alarme que ligou o PC
  desliga       se o PC foi ligado pelo alarme, o trabalho acabou e ninguém está usando: arma o próximo e desliga

Horários de trabalho: o início do autopilot (settings "hora"), os horários de publicação com vídeo
aprovado/agendado, a produção do vídeo longo e qualquer vídeo agendado. O PC acorda ANTES_MIN minutos antes.
Se você ligar o PC e usar (sessão ativa), nada é desligado.
"""
import json, os, sqlite3, subprocess, sys, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EST = os.path.join(PROJ, "storage", "estudio")
ESTADO = "/var/lib/mpt-agenda/estado.json"
ANTES_MIN = 10        # acorda tanto antes do horário
FOLGA_MIN = 15        # depois do último trabalho, espera isso antes de desligar
UPTIME_MIN = 20       # nunca desliga antes disso
JANELA_MIN = 20       # boot até isso depois do alarme conta como "ligado pelo alarme"


def cfg() -> dict:
    return json.load(open(os.path.join(EST, "settings.json")))


def agora(c) -> datetime:
    return datetime.now(ZoneInfo(c.get("timezone") or "America/Sao_Paulo"))


def db(sql, *a):
    con = sqlite3.connect(f"file:{os.path.join(EST, 'estudio.db')}?mode=ro", uri=True, timeout=10)
    try:
        return con.execute(sql, a).fetchall()
    finally:
        con.close()


def _hm(s, base: datetime) -> datetime:
    h, m = (int(x) for x in str(s).split(":"))
    return base.replace(hour=h, minute=m, second=0, microsecond=0)


def horarios_de_trabalho(c) -> list[datetime]:
    """Instantes (fuso do Estúdio) em que o PC precisa estar ligado, a partir de agora."""
    n = agora(c)
    out = []
    pendente_pub = db("SELECT COUNT(*) FROM videos WHERE status IN ('aprovado','agendado')")[0][0] > 0
    for d in range(0, 8):
        dia = n + timedelta(days=d)
        if c.get("ativo", True):
            out.append(_hm(c.get("hora", "08:00"), dia))
        if pendente_pub or d > 0:
            # publicações: os horários de postagem dos próximos dias valem se houver vídeo aprovado
            if pendente_pub:
                out += [_hm(h, dia) for h in c.get("horarios", [])]
        if c.get("longo_ativo") and dia.isoweekday() == int(c.get("longo_dia", 5)):
            out.append(_hm(c.get("longo_hora", "15:00"), dia))
    # vídeos já agendados para um horário certo
    for (quando,) in db("SELECT agendado_para FROM videos WHERE status='agendado' AND agendado_para<>''"):
        try:
            out.append(datetime.fromisoformat(quando).replace(tzinfo=n.tzinfo))
        except ValueError:
            pass
    return sorted(t for t in out if t > n)


def proximo_alarme(c) -> datetime | None:
    n = agora(c)
    for t in horarios_de_trabalho(c):
        a = t - timedelta(minutes=ANTES_MIN)
        if a > n + timedelta(minutes=2):
            return a
    return None


def salvar(**kw):
    os.makedirs(os.path.dirname(ESTADO), exist_ok=True)
    e = carregar(); e.update(kw)
    json.dump(e, open(ESTADO, "w"))


def carregar() -> dict:
    try:
        return json.load(open(ESTADO))
    except Exception:
        return {}


def arma(c=None) -> datetime | None:
    c = c or cfg()
    a = proximo_alarme(c)
    if not a:
        subprocess.run(["sh", "-c", "echo 0 > /sys/class/rtc/rtc0/wakealarm"])
        salvar(alarme=0)
        print("sem trabalho agendado; alarme limpo"); return None
    ep = int(a.timestamp())
    r = subprocess.run(["rtcwake", "-m", "no", "-t", str(ep)], capture_output=True, text=True)
    if r.returncode != 0:
        print("rtcwake falhou:", r.stderr.strip()); return None
    salvar(alarme=ep)
    print("alarme armado para", a.isoformat()); return a


def boot():
    e = carregar()
    alarme = e.get("alarme") or 0
    por_alarme = bool(alarme) and 0 <= time.time() - alarme <= JANELA_MIN * 60
    salvar(ligado_pelo_alarme=por_alarme, boot=time.time())
    print("ligado pelo alarme" if por_alarme else "ligado por uma pessoa")


def sessao_ativa() -> bool:
    """Alguém está usando o PC (sessão gráfica/terminal com atividade nos últimos minutos)."""
    out = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True).stdout
    for linha in out.splitlines():
        sid = linha.split()[0]
        p = subprocess.run(["loginctl", "show-session", sid, "-p", "Class", "-p", "IdleHint", "-p", "Type"],
                           capture_output=True, text=True).stdout
        d = dict(x.split("=", 1) for x in p.splitlines() if "=" in x)
        if d.get("Class") == "user" and d.get("Type") in ("x11", "wayland", "tty") and d.get("IdleHint") == "no":
            return True
    return False


def ocupado(c) -> str:
    """Motivo para continuar ligado, ou ''."""
    n = agora(c)
    if db("SELECT COUNT(*) FROM videos WHERE status IN ('fila','produzindo')")[0][0]:
        return "vídeo em produção"
    if c.get("ativo", True):
        h = _hm(c.get("hora", "08:00"), n)
        if n >= h - timedelta(minutes=ANTES_MIN) and c.get("ultima_execucao") != n.strftime("%Y-%m-%d"):
            return "autopilot de hoje ainda não rodou"
    for (quando,) in db("SELECT agendado_para FROM videos WHERE status='agendado' AND agendado_para<>''"):
        try:
            t = datetime.fromisoformat(quando).replace(tzinfo=n.tzinfo)
        except ValueError:
            continue
        if t <= n + timedelta(minutes=FOLGA_MIN):
            return "publicação agendada para agora ou já pendente"
    ult = db("SELECT MAX(atualizado_em) FROM videos")[0][0]
    if ult and time.time() - float(ult) < FOLGA_MIN * 60:
        return "o Estúdio mexeu em vídeos há pouco"
    return ""


def desliga():
    c = cfg(); e = carregar()
    if not e.get("ligado_pelo_alarme"):
        print("ligado por uma pessoa: não desliga"); return
    up = float(open("/proc/uptime").read().split()[0]) / 60
    if up < UPTIME_MIN:
        print(f"uptime {up:.0f} min: espera"); return
    if sessao_ativa():
        salvar(ligado_pelo_alarme=False)
        print("alguém está usando o PC: cancela o desligamento automático"); return
    m = ocupado(c)
    if m:
        print("segue ligado:", m); return
    arma(c)
    print("desligando"); subprocess.run(["systemctl", "poweroff"])


if __name__ == "__main__":
    {"arma": arma, "boot": boot, "desliga": desliga}[sys.argv[1]]()
