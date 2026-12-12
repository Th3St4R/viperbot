import asyncio
from pathlib import Path
from types import SimpleNamespace
import pytest
from app import main
from scripts.control import command

@pytest.mark.parametrize("op,arg", [
    ("reboot-vps",""), ("change-root-password",""), ("service","restart:reboot.service"),
    ("service","start:systemd-reboot.service"), ("delete-tunnel","ssh.service"),
    ("restart-tunnel","backpack-webui.service"), ("port","19999"), ("port","60001"),
])
def test_control_rejects(op,arg):
    with pytest.raises(ValueError):
        command(op,arg)

def test_allowed():
    for op,arg in [("service","restart:ctunnel@edge.service"), ("delete-tunnel","ctunnel-engine@edge.service"),
                   ("restart-tunnel","ctunnel@edge.service"), ("port","23000")]:
        assert command(op,arg)[-1] == arg
    paths = {r.path for r in main.app.routes}
    assert "/api/vps/reboot" not in paths and "/api/vps/password" not in paths
    assert "/api/ops/services/{unit}/action" in paths
    assert "systemctl reboot" not in Path("install.sh").read_text()
    assert "chpasswd" not in Path("scripts/viper-monitor-ops").read_text()

@pytest.mark.parametrize("path",["/api/ops/tunnels/restart-all","/api/ops/services/ctunnel@edge.service/action","/api/ops/analyzer/ram/stop"])
def test_require_owner(monkeypatch,path):
    monkeypatch.setattr(main,"client_ip",lambda req:"local")
    monkeypatch.setattr(main,"verify_password",lambda p:p=="correct")
    data={}
    async def body():
        return data
    req=SimpleNamespace(session={},method="POST",url=SimpleNamespace(path=path),json=body)
    for auth,pw,expected in [(False,"correct",401),(True,"",403),(True,"incorrect",403)]:
        req.session["authenticated"]=auth
        data["owner_password"]=pw
        with pytest.raises(main.HTTPException) as ex:
            asyncio.run(main.owner_operation(req))
        assert ex.value.status_code == expected
    data["owner_password"]="correct"
    asyncio.run(main.owner_operation(req))
