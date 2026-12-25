"""Short-lived HMAC workload credentials for SCC. Permissions are server-side only."""
from __future__ import annotations
import hashlib, hmac, json, os, re, secrets, sqlite3, time
from contextlib import closing
from pathlib import Path
from typing import Any
from .errors import AuthorizationError, ValidationError
from .identity import AuthenticatedPrincipal

KID_RE=re.compile(r"^[A-Za-z0-9._-]{1,64}$")
DEFAULT_AUDIENCE="scc-workload-api"

def _b64e(raw: bytes)->str:
    import base64
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

def _b64d(value: str)->bytes:
    import base64
    if not isinstance(value,str) or not value or len(value)>16384: raise ValueError("bad base64")
    return base64.urlsafe_b64decode(value+"="*(-len(value)%4))

def _json(value: Any)->bytes:
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")

def issue_workload_token(*,key_id:str,secret:str,issuer:str,principal_id:str,motor_id:str,
                         audience:str=DEFAULT_AUDIENCE,lifetime_seconds:int=60,now:int|None=None)->str:
    """Issue a unique short-lived token for one request; never reuse it."""
    if not KID_RE.fullmatch(key_id) or not isinstance(secret,str) or len(secret.encode())<32:
        raise ValidationError("invalid workload key id or secret (minimum 32 bytes)")
    if not 1<=lifetime_seconds<=300: raise ValidationError("token lifetime must be 1..300 seconds")
    issued=int(time.time()) if now is None else int(now)
    header={"alg":"HS256","typ":"SCC-WORKLOAD","kid":key_id}
    claims={"iss":issuer,"sub":principal_id,"motor_id":motor_id,"aud":audience,
            "iat":issued,"exp":issued+lifetime_seconds,"jti":secrets.token_urlsafe(24)}
    signing=_b64e(_json(header))+"."+_b64e(_json(claims))
    sig=hmac.new(secret.encode(),signing.encode("ascii"),hashlib.sha256).digest()
    return signing+"."+_b64e(sig)

class WorkloadTokenVerifier:
    """Verifies per-workload HMAC tokens and rejects jti replay in SCC's canonical DB."""
    def __init__(self,database:str|Path,key_config:dict[str,Any],*,audience:str=DEFAULT_AUDIENCE,clock_skew_seconds:int=15):
        self.database=str(database); self.audience=audience; self.clock_skew_seconds=clock_skew_seconds
        if self.database==":memory:" or not isinstance(key_config,dict) or not key_config:
            raise ValidationError("workload verifier requires file-backed DB and non-empty key config")
        self.keys={}
        for kid,cfg in key_config.items():
            if not isinstance(kid,str) or not KID_RE.fullmatch(kid) or not isinstance(cfg,dict): raise ValidationError("invalid workload key entry")
            secret,issuer,subject,motor=cfg.get("secret"),cfg.get("issuer"),cfg.get("principal_id"),cfg.get("motor_id")
            permissions=cfg.get("permissions")
            if not isinstance(secret,str) or len(secret.encode())<32: raise ValidationError(f"{kid}: secret must be at least 32 bytes")
            if not all(isinstance(v,str) and v.strip() for v in (issuer,subject,motor)): raise ValidationError(f"{kid}: issuer, principal_id and motor_id required")
            if not isinstance(permissions,list) or not permissions or any(not isinstance(p,str) or not p.strip() for p in permissions): raise ValidationError(f"{kid}: explicit permissions required")
            self.keys[kid]={"secret":secret,"issuer":issuer,"principal_id":subject,"motor_id":motor,"permissions":frozenset(permissions)}
        Path(self.database).expanduser().parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.database,timeout=10)) as conn:
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("CREATE TABLE IF NOT EXISTS scc_workload_token_jti(jti_hash TEXT PRIMARY KEY,expires_at INTEGER NOT NULL,consumed_at INTEGER NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_scc_workload_token_expiry ON scc_workload_token_jti(expires_at)")
            conn.commit()

    @classmethod
    def from_environment(cls,database:str|Path):
        raw=os.environ.get("SCC_WORKLOAD_TOKEN_KEYS","").strip()
        if not raw: return None
        try: config=json.loads(raw)
        except json.JSONDecodeError: raise ValidationError("SCC_WORKLOAD_TOKEN_KEYS must be valid JSON") from None
        audience=os.environ.get("SCC_WORKLOAD_TOKEN_AUDIENCE",DEFAULT_AUDIENCE).strip() or DEFAULT_AUDIENCE
        return cls(database,config,audience=audience)

    def resolve(self,environ:dict[str,Any])->AuthenticatedPrincipal|None:
        token=environ.get("HTTP_X_SCC_WORKLOAD_TOKEN","")
        if not isinstance(token,str) or not token: return None
        try:
            parts=token.split(".")
            if len(parts)!=3: raise ValueError("format")
            header=json.loads(_b64d(parts[0])); claims=json.loads(_b64d(parts[1]))
            if not isinstance(header,dict) or not isinstance(claims,dict): raise ValueError("json")
            kid=header.get("kid")
            if header!={"alg":"HS256","typ":"SCC-WORKLOAD","kid":kid}: raise ValueError("header")
            key=self.keys.get(kid)
            if key is None: raise ValueError("kid")
            signed=(parts[0]+"."+parts[1]).encode("ascii")
            expected=hmac.new(key["secret"].encode(),signed,hashlib.sha256).digest()
            if not hmac.compare_digest(expected,_b64d(parts[2])): raise ValueError("signature")
            now=int(time.time()); issued=claims.get("iat"); expiry=claims.get("exp")
            if (not isinstance(issued,int) or isinstance(issued,bool) or not isinstance(expiry,int) or isinstance(expiry,bool)
                or issued>now+self.clock_skew_seconds or expiry<=now-self.clock_skew_seconds
                or expiry<=issued or expiry-issued>300): raise ValueError("time")
            if (claims.get("iss"),claims.get("sub"),claims.get("motor_id"),claims.get("aud")) != (
                key["issuer"],key["principal_id"],key["motor_id"],self.audience): raise ValueError("identity")
            jti=claims.get("jti")
            if not isinstance(jti,str) or not 20<=len(jti)<=128: raise ValueError("jti")
            digest=hashlib.sha256(jti.encode()).hexdigest()
            with closing(sqlite3.connect(self.database,timeout=10,isolation_level=None)) as conn:
                conn.execute("PRAGMA busy_timeout=10000"); conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM scc_workload_token_jti WHERE expires_at < ?",(now,))
                try: conn.execute("INSERT INTO scc_workload_token_jti VALUES(?,?,?)",(digest,expiry,now))
                except sqlite3.IntegrityError:
                    conn.rollback(); raise ValueError("replay") from None
                conn.commit()
            return AuthenticatedPrincipal(key["principal_id"],key["permissions"],key["issuer"],key["motor_id"],kid,hashlib.sha256(key["secret"].encode()).hexdigest())
        except (ValueError,TypeError,KeyError,UnicodeDecodeError,json.JSONDecodeError,sqlite3.Error):
            raise AuthorizationError("workload credential is invalid, expired, or already used") from None
