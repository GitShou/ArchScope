"""Static browser request traces from synthetic JS/TS only."""

import json

from archscope.client_analysis import analyze


def test_page_component_hook_and_swr_apply_fetcher_base_and_provenance():
    data = analyze(
        {
            "src/app/(home)/users/page.tsx": """import View from '@/View';
export default function Page(){return <View/>}""",
            "src/View.tsx": """import {useRows as load} from './hooks';
export default function View(){return <div>{load()}</div>}""",
            "src/hooks.ts": """import useSWR from 'swr';
import {fetcher} from './http';
export function useRows(){return useSWR('/users?token=SECRET',fetcher)}""",
            "src/http.ts": """import axios from 'axios';
const http=axios.create({baseURL:'/api'});
export const fetcher=(url:string)=>http.get(url);""",
        }
    )
    assert not data["errors"]
    (call,) = data["calls"]
    assert (call["method"], call["path"], call["origin"]) == ("GET", "/api/users", "")
    assert [s["label"] for s in call["steps"]] == [
        "/users",
        "Page",
        "View",
        "useRows",
        "SWR",
        "axios",
    ]
    assert call["steps"][-1]["file"] == "src/http.ts"
    assert "SECRET" not in json.dumps(data)


def test_keys_are_not_requests_if_the_fetcher_uses_a_different_variable():
    data = analyze(
        {
            "pages/index.tsx": """import useSWR from 'swr';
const load=url=>fetch(CONFIG);
export default function Page(){return useSWR('/wrong',load)}"""
        }
    )
    (row,) = data["calls"]
    assert not row["path"]


def test_shadowed_names_ignored_and_unrelated_functions_are_not_attached_to_pages():
    data = analyze(
        {
            "app/page.tsx": """import axios from 'axios';
const URL='/wrong';
function load(URL){return fetch(URL)}
function unrelated(){return fetch('/unused')}
function local(axios,fetch){axios.get('/wrong');fetch('/wrong')}
export default function Page(){return load(getUrl())}""",
            "other.js": """function fetch(){return 1} fetch('/wrong');""",
        }
    )
    assert [c["path"] for c in data["calls"]] == ["", "/unused"]
    assert [s["label"] for s in data["calls"][0]["steps"]] == ["/", "Page", "load", "fetch"]
    assert [s["label"] for s in data["calls"][1]["steps"]] == ["unrelated", "fetch"]


def test_conditional_method_spread_and_safe_urls():
    data = analyze(
        {
            "pages/user/[id].tsx": """import request from 'axios';
export default function Details({id}) {
 fetch('/x',{method:'GET',...args});
 fetch('/y',{...args,method:'POST'});
 request.get('/z',{baseURL:'https://private.test:8090/v1'});
 fetch('https://user:SECRET@private.test/private?secret');
 fetch('/users/'+id+'?auth=SECRET');
}"""
        }
    )
    assert [(c["method"], c["path"]) for c in data["calls"]] == [
        ("?", "/x"),
        ("POST", "/y"),
        ("GET", "/v1/z"),
        ("GET", ""),
        ("GET", "/users/:param"),
    ]
    assert data["calls"][2]["port"] == 8090 and data["calls"][2]["origin"]
    assert all(s not in json.dumps(data) for s in ("SECRET", "private.test"))


def test_swr_inline_loader_and_direct_fetch_in_server_side_export():
    data = analyze(
        {
            "pages/app.tsx": """import useSWR from 'swr';
export default function Page(){return useSWR('/users',url=>fetch(url))}
export function getServerSideProps(){return fetch('/props')}
"""
        }
    )
    assert {(c["method"], c["path"]) for c in data["calls"]} == {
        ("GET", "/users"),
        ("GET", "/props"),
    }
    assert all(c["steps"][0]["label"] == "/app" for c in data["calls"])


def test_swr_array_keys_and_zero_argument_loader():
    result = analyze(
        {
            "app/page.tsx": """import useSWR from 'swr';
export default function Home(){
 useSWR('/wrong',()=>fetch(CONFIG));
 useSWR(['/items',token],([url,token])=>fetch(url));
}"""
        }
    )
    assert [c["path"] for c in result["calls"]] == ["", "/items"]


def test_changed_axios_config_is_not_reused():
    result = analyze(
        {
            "page.ts": """import axios from 'axios';
const cfg={url:'/wrong'};
cfg.url=other;
axios(cfg);
const c=axios.create({baseURL:'/wrong'});
c.defaults.baseURL=other;
c.get('/users');
"""
        }
    )
    first, second = result["calls"]
    assert not first["path"]
    assert second["origin"] == "dynamic" and second["path"] == "/users"
    assert "/wrong" not in json.dumps(result)


def test_failed_import_candidates_and_parse_limits_are_reported(monkeypatch):
    from archscope import client_analysis, server_symbols

    files = {
        "app/page.tsx": """import load from '../data';
export default function Page(){load();fetch('/first');fetch('/second')}""",
        "data.ts": "export default function load(){fetch('/not-the-page')}",
        "data.js": "function broken({",
    }
    data = analyze(files)
    assert data["errors"] == ["data.js"]
    assert {c["path"] for c in data["calls"] if c["steps"][0]["kind"] == "page"} == {
        "/first",
        "/second",
    }
    monkeypatch.setattr(client_analysis, "_MAX_CALLS", 1)
    limited = analyze(files)
    assert len(limited["calls"]) == 1 and limited["issues"][0]["file"] == "app/page.tsx"
    monkeypatch.setattr(server_symbols, "_MAX_FILE_NODES", 2)
    failed = analyze(files)
    assert failed["errors"] == sorted(files) and failed["calls"] == []
    monkeypatch.setattr(server_symbols, "_MAX_NODES", 0)
    assert analyze({"a.ts": ""})["errors"] == ["a.ts"]
