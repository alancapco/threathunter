"""Synthetic mTLS integration, only temporary credentials and SQLite."""
import concurrent.futures
import json
import ssl
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import HTTPServer
from session_store import Store
from s1_server import Handler
from test_session_store import SCOPE

class TLS(unittest.TestCase):
    def test_http_certificate_and_session_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            def openssl(*args):
                subprocess.run(["openssl", *args], cwd=p, check=True, capture_output=True)
            openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "1", "-subj", "/CN=synthetic-ca", "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-addext", "subjectKeyIdentifier=hash")
            for name, san in [("server", "DNS:localhost"), ("driver", "URI:urn:threathunter:lab:test-driver"), ("executor", "URI:urn:threathunter:lab:executor"), ("wrong", "URI:urn:wrong")]:
                openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", name+".key", "-out", name+".csr", "-subj", "/CN="+name)
                (p/(name+".ext")).write_text("subjectAltName="+san+"\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage="+("serverAuth" if name=="server" else "clientAuth")+"\n")
                openssl("x509", "-req", "-in", name+".csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", name+".crt", "-days", "1", "-extfile", name+".ext")
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_3
            context.verify_mode = ssl.CERT_REQUIRED
            context.load_cert_chain(p/"server.crt", p/"server.key")
            context.load_verify_locations(p/"ca.crt")
            server = HTTPServer(("127.0.0.1", 0), Handler)
            server.store = Store(str(p/"state.sqlite"), SCOPE, "synthetic-password-only")
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = "https://localhost:"+str(server.server_port)
            def request(who, path, data=None, token=None):
                ctx = ssl.create_default_context(cafile=str(p/"ca.crt"))
                if who:
                    ctx.load_cert_chain(p/(who+".crt"),p/(who+".key"))
                headers = {"Content-Type":"application/json"}
                if token:
                    headers["Authorization"]="Bearer "+token
                req = urllib.request.Request(url+path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
                try:
                    with urllib.request.urlopen(req,context=ctx,timeout=3) as response:
                        return response.status,json.load(response)
                except urllib.error.HTTPError as e:
                    return e.code,json.load(e)
            login={"username":"demo-user","password":"synthetic-password-only","scope":SCOPE}
            try:
                with self.assertRaises((urllib.error.URLError, ssl.SSLError, ConnectionError)):
                    request(None,"/v1/login",login)
                self.assertEqual(request("wrong","/v1/login",login)[0],403)
                self.assertEqual(request("executor","/v1/login",login)[0],403)
                self.assertEqual(request("executor","/v1/test-resource")[0],403)
                self.assertEqual(request("driver","/v1/control/session-status",{})[0],403)
                target=request("driver","/v1/login",login)[1]
                unrelated=request("driver","/v1/login",login)[1]
                body={"session_ref":target["session_ref"],"scope":SCOPE}
                self.assertEqual(request("executor","/v1/control/session-revoke",dict(body,scope=dict(SCOPE,run_id="other")))[0],404)
                first=request("executor","/v1/control/session-revoke",body)
                self.assertEqual(first,request("executor","/v1/control/session-revoke",body))
                self.assertEqual(request("driver","/v1/test-resource",token=target["token"])[0],401)
                self.assertEqual(request("driver","/v1/test-resource",token=unrelated["token"])[0],200)
                fresh=request("driver","/v1/login",login)[1]
                self.assertEqual(request("driver","/v1/test-resource",token=fresh["token"])[0],200)
                self.assertEqual(request("executor","/v1/control/session-status",dict(body,url="http://invalid"))[0],400)
                def revoke(_):
                    s=Store(str(p/"state.sqlite"),SCOPE,"synthetic-password-only")
                    try:return s.control(target["session_ref"],SCOPE,True)
                    finally:s.db.close()
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    self.assertTrue(all(x["state"]=="revoked" for x in pool.map(revoke,range(8))))
            finally:
                server.shutdown();server.server_close();thread.join();server.store.db.close()
            with self.assertRaises(urllib.error.URLError):
                request("executor","/v1/control/session-status",body)
            # A transport failure has no authoritative state response: UNKNOWN,
            # never evidence that revocation succeeded.

if __name__ == "__main__":
    unittest.main()
