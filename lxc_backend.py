"""LXC guest backend for Podroid (Docker escape).

Guests are Alpine 3.24 arm64 LXC containers: 1 vCPU, 512MB, 30min TTL.
Commands are argument lists, never a shell.
"""
import subprocess, time

TTL_SECONDS = 1800
MAX_GUESTS = 8

def run(args, timeout=180):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)

def create(name):
    r = run(["lxc-create","-t","download","-n",name,"--","-d","alpine","-r","3.24","-a","arm64"])
    if r.returncode: return {"ok":False,"error":r.stderr.strip()[-500:]}
    r = run(["lxc-start","-n",name])
    return {"ok":r.returncode==0,"name":name,"ttl_seconds":TTL_SECONDS,"expires_at":int(time.time())+TTL_SECONDS,"backend":"lxc"}

def delete(name):
    run(["lxc-stop","-n",name],timeout=45)
    r = run(["lxc-destroy","-n",name],timeout=45)
    return {"ok":r.returncode==0,"name":name}

def list_guests():
    r = run(["lxc-ls","--fancy"],timeout=20)
    return {"ok":r.returncode==0,"output":r.stdout}
