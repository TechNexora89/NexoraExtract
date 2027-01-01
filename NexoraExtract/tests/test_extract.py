import os,tempfile,unittest,json,io
from pathlib import Path
from unittest.mock import patch
os.environ["NEXORAEXTRACT_HOME"]=tempfile.mkdtemp(prefix="nexoraextract-test-")
from nexoraextract.engine import *
from nexoraextract import app as service
from fastapi.testclient import TestClient
from openpyxl import load_workbook

class EngineTests(unittest.TestCase):
    def test_sample_pipeline(self):
        status,rows,stats,logs=service.run_extract(service.Job(name="Sample").model_dump())
        self.assertEqual(status,"completed")
        self.assertEqual((stats["extracted"],stats["records"],stats["duplicates"],stats["comparisons"]),(37,36,1,12))
        self.assertEqual(len(logs),3)
        self.assertEqual(len(compare(rows)),12)
    def test_xpath_and_missing(self):
        rows=extract('<div class="card"><b>Test</b><i>EUR 12,50</i></div>','https://example.com/','test','//div',{"name":".//b","price":".//i","availability":".//p","url":".//a/@href"})
        self.assertEqual(rows[0]["price_value"],"12.50")
        self.assertEqual(rows[0]["currency"],"EUR")
        self.assertEqual(clean(rows)[1]["missing"],1)
    def test_prices(self):
        self.assertEqual(parse_price("GBP 1,249.95"),"1249.95")
        self.assertIsNone(parse_price("Unavailable"))
        self.assertEqual(currency("$19"),"$")
    def test_robots_disallow(self):
        calls=[]
        def transport(url):
            calls.append(url);return 200,"text/plain","User-agent: *\nDisallow: /private"
        f=Fetcher(transport,sleep=lambda _:None)
        with self.assertRaisesRegex(ValueError,"robots"):f.fetch("https://example.com/private")
        self.assertEqual(len(calls),1)
    def test_robots_missing(self):
        def transport(url):
            if url.endswith("robots.txt"):return 404,"",""
            return 200,"text/html","<html>fixture</html>"
        self.assertIn("fixture",Fetcher(transport,sleep=lambda _:None).fetch("https://example.com/public"))
    def test_robots_unavailable(self):
        with self.assertRaisesRegex(ValueError,"verify"):Fetcher(lambda url:(503,"",""),sleep=lambda _:None).fetch("https://example.com/")
    def test_no_redirect_bypass(self):
        def transport(url):return (404,"","") if url.endswith("robots.txt") else (302,"","")
        with self.assertRaisesRegex(ValueError,"302"):Fetcher(transport,sleep=lambda _:None).fetch("https://example.com/")
    def test_url_validation(self):
        for u in ["file:///etc/passwd","https://user:pass@example.com/","http://example.com:8080/","http://example.com/#f"]:
            with self.assertRaises(ValueError):validate_url(u)
    def test_private_dns(self):
        with patch("socket.getaddrinfo",return_value=[(2,1,6,"",("127.0.0.1",80))]):
            with self.assertRaisesRegex(ValueError,"Private"):public_addresses("example.com",80)
    def test_exports(self):
        _,rows,_,_=service.run_extract(service.Job(name="Test").model_dump())
        rows[0]["name"]="=1+1"
        data,_=export_rows(rows,"csv");self.assertIn("'=1+1",data.decode("utf-8-sig"))
        data,_=export_rows(rows,"xlsx");w=load_workbook(io.BytesIO(data))
        self.assertEqual(w.active.max_row,37)
        self.assertEqual(w.active["A2"].data_type,"s")
        self.assertEqual(len(json.loads(export_rows(rows,"json")[0])),36)
    def test_cross_currency_no_comparison(self):
        rows=[{"source":"a","name":"x","price_value":"10","currency":"USD"},{"source":"b","name":"x","price_value":"12","currency":"EUR"}]
        self.assertEqual(compare(rows),[])

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.c=TestClient(service.app,base_url="http://127.0.0.1:8767")
        self.h={"X-Nexora-Local":"1"}
    def test_api_roundtrip(self):
        r=self.c.post("/api/jobs",json={"name":"Offline"},headers=self.h);self.assertEqual(r.status_code,200,r.text)
        ids=r.json();service.process_one()
        r=self.c.get("/api/runs/"+str(ids["run_id"]));self.assertEqual(r.json()["stats"]["records"],36)
        x=self.c.get("/api/runs/"+str(ids["run_id"])+"/export/xlsx");self.assertEqual(x.status_code,200)
        self.assertEqual(self.c.get("/api/trends/"+str(ids["id"])).status_code,200)
        self.assertEqual(self.c.post("/api/jobs/"+str(ids["id"])+"/run",headers=self.h).status_code,200)
        service.process_one()
        self.assertEqual(len(self.c.get("/api/trends/"+str(ids["id"])).json()),2)
    def test_permissions(self):
        self.assertEqual(self.c.post("/api/jobs",json={"name":"Live","mode":"live","sources":["https://example.com/"]},headers=self.h).status_code,400)
        self.assertEqual(self.c.post("/api/jobs",json={"name":"Blocked"}).status_code,403)
        self.assertEqual(self.c.post("/api/jobs",json={"name":"Blocked"},headers=self.h|{"Origin":"https://other.example"}).status_code,403)
        self.assertEqual(self.c.get("/",headers={"Host":"evil.example"}).status_code,403)
    def test_schedule_pause(self):
        r=self.c.post("/api/jobs",json={"name":"Schedule","interval":15},headers=self.h).json()
        self.assertEqual(self.c.post("/api/jobs/"+str(r["id"])+"/pause",headers=self.h).status_code,200)
        j=next(x for x in self.c.get("/api/jobs").json() if x["id"]==r["id"])
        self.assertEqual(j["interval"],0);service.process_one()
    def test_duplicate_run_prevention(self):
        r=self.c.post("/api/jobs",json={"name":"Queue test"},headers=self.h).json()
        self.assertEqual(self.c.post("/api/jobs/"+str(r["id"])+"/run",headers=self.h).status_code,409)
        service.process_one()

if __name__=="__main__":unittest.main()
