"""Wiki-local ontology, canonical statements and their two endpoint views."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
import difflib
from pathlib import Path
import re
import subprocess

import yaml

from .contracts import ContractError
from .documents import collect_pages
from .graph import BODY_LINK_RE, resolve_link
from .schema import issue


SOURCE = "_templates/ontology.yaml"
PREFIX = "x-llmwiki-"
CLASS_KEYS = {"id", "label", "description", "parent", "types", "deprecated", "replaced_by"}
PRED_KEYS = {"id", "label", "description", "inverse", "inverse_label", "domain", "range", "cardinality",
             "symmetric", "fields", "deprecated", "replaced_by", "examples"}


def folded(name):
    return "".join(c for c in name.casefold() if c.isalnum())


def vocabulary(text):
    raw = yaml.safe_load(text)
    problems = []
    if not isinstance(raw, dict) or raw.keys() - {"version", "description", "classes", "predicates"} or type(raw.get("version", 1)) != int or raw.get("version", 1) != 1:
        raise ValueError("invalid ontology header")
    def terms(group, allowed):
        result = {}
        entries = raw.get(group)
        if not isinstance(entries, list) or not entries:
            problems.append(f"{group} must be a non-empty list")
            return {}
        for row in entries:
            if not isinstance(row, dict) or row.keys() - allowed or not isinstance(row.get("id"), str) or not re.fullmatch("[a-z][a-z0-9_]*", row["id"]):
                problems.append(f"invalid {group} entry")
                continue
            name = row["id"]
            if name in result:
                problems.append("duplicate " + name)
            result[name] = {"label": name.replace("_", " "), **row}
        return result
    classes = terms("classes", CLASS_KEYS)
    predicates = terms("predicates", PRED_KEYS)
    claimed, occupied = set(), set(predicates)
    if "thing" not in classes or classes.get("thing", {}).get("parent"):
        problems.append("thing must be the root")
    for key, row in classes.items():
        node, chain = key, set()
        while node != "thing":
            if not isinstance(node, str) or node not in classes or node in chain:
                problems.append(f"{key}: unknown or cyclic parent")
                break
            chain.add(node)
            node = classes[node].get("parent")
        types = row.get("types", [])
        if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
            problems.append(f"{key}: invalid types")
        else:
            for name in types:
                if name in claimed:
                    problems.append(f"{name}: page type claimed twice")
                claimed.add(name)
    for key, row in predicates.items():
        inverse = row.get("inverse")
        if row.get("symmetric") is True:
            if inverse:
                problems.append(f"{key}: symmetric predicate has inverse")
        elif not isinstance(inverse, str) or not re.fullmatch("[a-z][a-z0-9_]*", inverse) or inverse in occupied:
            problems.append(f"{key}: missing or duplicate inverse")
        else:
            occupied.add(inverse)
        if row.get("cardinality", "many") not in ("one", "many"):
            problems.append(f"{key}: invalid cardinality")
        for field in ("domain", "range", "fields"):
            values = row.get(field, [])
            if not isinstance(values, list) or not all(isinstance(v, str) and (field == "fields" or v in classes) for v in values):
                problems.append(f"{key}: invalid {field}")
    for group in (classes, predicates):
        for key, row in group.items():
            if "replaced_by" in row and (not isinstance(row["replaced_by"], str) or row["replaced_by"] not in group):
                problems.append(f"{key}: missing replacement")
    if problems:
        raise ValueError("\n".join(problems))
    return classes, predicates, raw.get("description", "")


class Ontology:
    def __init__(self, root, pages=None, *, growth=False):
        self.root = Path(root).resolve()
        self.pages = {p:v for p,v in (pages if pages is not None else collect_pages(root)).items()
                      if "/" in p and not p.startswith("sources/")}
        self.issues, self.statements = [], []
        self.classes, self.predicates, self.records = {}, {}, {}
        self.terms, self.by_type, self.names = {}, {}, defaultdict(list)
        self.file = self.root / SOURCE
        self.enabled = self.file.is_file()
        self.problems = []
        self.description = ""
        if self.enabled:
            try:
                self.classes, self.predicates, self.description = vocabulary(self.file.read_text())
            except (yaml.YAMLError, ValueError) as exc:
                self.problems = str(exc).splitlines()
                self.issues.append(issue(SOURCE, "ontology_invalid", str(exc), "ontology"))
                return
        if growth:
            self._growth()
        if not self.enabled:
            for path, p in self.pages.items():
                for key in ("kind", "relations"):
                    if PREFIX + key in p.frontmatter:
                        self.add(path, "ontology_missing", "missing " + SOURCE, key)
            return
        for key, row in self.predicates.items():
            self.terms[key] = key
            if row.get("inverse"):
                self.terms[row["inverse"]] = key
        self.by_type = {t:k for k,c in self.classes.items() for t in c.get("types", [])}
        for path, page in self.pages.items():
            self._page(path, page)
        self._statements()
        for path, rec in self.records.items():
            for alias in rec["aliases"]:
                if any(other != path and on in {"title", "alias"} for other, _, on in self.names[folded(alias)]):
                    self.add(path, "alias_collision", alias, "aliases", "warning")

    def add(self, path, code, detail, field, severity="error"):
        self.issues.append(issue(path, code, detail, PREFIX + field, severity))

    def _growth(self):
        try:
            result = subprocess.run(["git", "show", "HEAD:./" + SOURCE], cwd=self.root, capture_output=True, text=True, check=True)
            old_classes, old_preds, _ = vocabulary(result.stdout)
        except (ValueError, OSError, yaml.YAMLError, subprocess.CalledProcessError):
            if self.enabled:
                self.issues.append(issue(SOURCE,"ontology_growth_unchecked","no readable committed ontology","ontology","info"))
            return
        for old, new, fields in ((old_classes,self.classes,("parent",)),(old_preds,self.predicates,("inverse","symmetric"))):
            for name, row in old.items():
                if name not in new:
                    self.issues.append(issue(SOURCE, "ontology_term_removed", name, name))
                elif any(row.get(k, False) != new[name].get(k, False) for k in fields):
                    self.issues.append(issue(SOURCE, "ontology_term_redefined", name, name))

    def require(self):
        if self.problems:
            raise ContractError("ONTOLOGY_INVALID","Invalid ontology",{"problems":self.problems})
        if not self.enabled:
            raise ContractError("ONTOLOGY_MISSING","Use wiki_links or wiki_backlinks for untyped links")

    def lineage(self, key):
        chain = []
        while key:
            chain.append(key)
            key = self.classes[key].get("parent")
        return list(reversed(chain))

    def _page(self, path, page):
        fm = page.frontmatter
        base = self.by_type.get(page.type, "thing")
        kind = fm.get(PREFIX + "kind", base)
        if not isinstance(kind, str) or kind not in self.classes:
            self.add(path, "kind_unknown", str(kind) + "; suggestions " + str(difflib.get_close_matches(str(kind), self.classes)), "kind")
            kind = base
        elif base not in self.lineage(kind):
            self.add(path, "kind_not_allowed", f"{kind} must descend from {base}", "kind")
        if self.classes[kind].get("deprecated"):
            self.add(path,"kind_deprecated",str(self.classes[kind].get("replaced_by")), "kind", "warning")
        aliases = fm.get(PREFIX + "aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(v, str) and v.strip() for v in aliases):
            self.add(path, "alias_malformed", "aliases must be non-empty strings", "aliases")
            aliases = []
        self.records[path] = dict(page_class=kind, class_path=self.lineage(kind), aliases=aliases, relations=[])
        identity = fm.get(PREFIX + "identity", {})
        names = [(page.title, "title"), (Path(path).stem,"filename"), (Path(path).name,"filename"),
                 *((alias, "alias") for alias in aliases)]
        if isinstance(identity, dict):
            names.append((identity.get("project_id"),"project_id"))
            if isinstance(identity.get("aliases"), list):
                names.extend((a,"identity_alias") for a in identity["aliases"])
        for n, on in names:
            if isinstance(n, str):
                self.names[folded(n)].append((path,n,on))

    def canonical(self, path, predicate, target):
        key = self.terms[predicate]
        if self.predicates[key].get("symmetric"):
            first, second = sorted([path, target])
            return first,key,second
        return (path,key,target) if key == predicate else (target,key,path)

    def _statements(self):
        seen = {}
        unique_objects = defaultdict(list)
        for path, page in self.pages.items():
            raw = page.frontmatter.get(PREFIX + "relations", [])
            if not isinstance(raw, list):
                self.add(path,"relation_malformed","relations must be a list","relations")
                raw = []
            entries = [(entry, f"relations[{i}]", "relation") for i,entry in enumerate(raw)]
            for key, pred in self.predicates.items():
                for field in pred.get("fields", []):
                    values = page.frontmatter.get(field, [])
                    for target in values if isinstance(values, list) else [values]:
                        entries.append(({"predicate":key,"target":target},field,"field"))
            for entry, pos, origin in entries:
                def finding(code, detail, severity="error"):
                    self.add(path, code, pos + ": " + detail, "relations", severity)
                if (not isinstance(entry, dict) or entry.keys() - {"predicate","target","note","since"}
                    or not all(isinstance(entry.get(k), str) for k in ("predicate","target"))
                    or "note" in entry and not isinstance(entry["note"], str)):
                    finding("relation_malformed", "invalid relation mapping")
                    continue
                if "since" in entry:
                    try:
                        date.fromisoformat(str(entry["since"]))
                    except ValueError:
                        finding("relation_malformed", "invalid since date")
                        continue
                pred = entry["predicate"]
                if pred not in self.terms:
                    finding("relation_unknown_predicate", pred + "; suggestions " + str(difflib.get_close_matches(pred, self.terms)))
                    continue
                target = resolve_link(entry["target"], path, self.pages)
                if target is None or target == path:
                    finding("relation_self" if target else "relation_target_missing", entry["target"])
                    continue
                a, key, b = self.canonical(path,pred,target)
                term = self.predicates[key]
                if term.get("deprecated"):
                    finding("relation_deprecated", str(term.get("replaced_by")),"warning")
                if (a,key,b) in seen:
                    finding("relation_duplicate", f"already stated on {seen[a,key,b]}", "warning")
                    continue
                seen[a,key,b] = path
                for endpoint, slot in ((a,"domain"),(b,"range")):
                    allowed = term.get(slot, [])
                    if not term.get("symmetric") and allowed and not set(allowed).intersection(self.records[endpoint]["class_path"]):
                        finding("relation_" + slot, f"{endpoint} must be in {allowed}", "warning")
                if term.get("cardinality") == "one":
                    unique_objects[a, key].append((path, pos))
                statement = dict(subject=a, predicate=key, object=b, stated_on=path, stated_as=pred, origin=origin)
                statement.update({k:str(entry[k]) for k in ("note","since") if k in entry})
                self.statements.append(statement)
                for end, other in ((a,b),(b,a)):
                    inverse = term.get("inverse",key)
                    name = key if end == a else inverse
                    row = dict(predicate=name, label=term.get("label") if end==a else term.get("inverse_label",inverse.replace("_"," ")),
                               page=other, title=self.pages[other].title, direction="outgoing" if end==path else "incoming",
                               stated_on=path, **{"class":self.records[other]["page_class"]})
                    if "note" in entry:
                        row["note"] = entry["note"]
                    self.records[end]["relations"].append(row)

        for (subject, predicate), locations in unique_objects.items():
            if len(locations) > 1:
                for path, position in locations:
                    self.add(path, "relation_cardinality",
                             f"{position}: more than one object for {subject} {predicate}", "relations", "warning")

    def resolve(self, name):
        self.require()
        key = folded(name)
        matches = {}
        for path, n, on in self.names.get(key, []):
            matches.setdefault(path, dict(page=path,title=self.pages[path].title,matched=n,on=on,**{"class":self.records[path]["page_class"]}))
        close = []
        if not matches:
            candidates = difflib.get_close_matches(key,self.names,n=5,cutoff=.6)
            candidates.extend(k for k in self.names if len(key)>=4 and key in k)
            for candidate in candidates:
                for path,_,_ in self.names[candidate]:
                    if path not in close:
                        close.append(path)
        return dict(kind="resolve",name=name,matches=list(matches.values()),close=close[:5])

    def page(self, name):
        self.require()
        path = name.removeprefix("/")
        if path in self.pages:
            return path
        result = self.resolve(name)
        if len(result["matches"]) == 1:
            return result["matches"][0]["page"]
        raise ContractError("PAGE_NOT_FOUND","Page does not uniquely resolve",{"suggestions":result["close"] or [m["page"] for m in result["matches"]]})

    def links(self, path):
        typed = {r["page"] for r in self.records[path]["relations"]}
        rows = {}
        for line in self.pages[path].body.splitlines():
            for raw in BODY_LINK_RE.findall(line):
                target = resolve_link(raw,path,self.pages)
                if target and target not in rows:
                    rows[target] = dict(page=target,title=self.pages[target].title,context=line[:300])
        return rows, [v for p,v in rows.items() if p not in typed]

    def relations(self, page):
        path = self.page(page)
        return dict(kind="relations",page=path,title=self.pages[path].title,**self.records[path],
                    untyped_links=self.links(path)[1],issues=[i for i in self.issues if i["file"] == path])

    def coverage(self):
        by_pred = Counter(s["predicate"] for s in self.statements)
        by_class = Counter(r["page_class"] for r in self.records.values())
        groups = defaultdict(list)
        body = untyped = 0
        for p in self.pages:
            links, free = self.links(p)
            body += len(links)
            untyped += len(free)
        for s in self.statements:
            if s["predicate"] == "related_to":
                group = tuple(sorted(self.records[s[k]]["page_class"] for k in ("subject","object")))
                groups[group].append(s.get("note",""))
        pairs = [dict(classes=list(g),count=len(notes),notes=sorted(n for n in notes if n)) for g,notes in groups.items()]
        parents = {c.get("parent") for c in self.classes.values()}
        return dict(pages=len(self.pages),statements=len(self.statements),by_predicate=dict(by_pred),by_class=dict(by_class),
                    unused_predicates=sorted(self.predicates.keys()-by_pred.keys()),fallback_share=by_pred["related_to"]/max(1,len(self.statements)),
                    fallback_groups=sorted(pairs,key=lambda g:(-g["count"],g["classes"])), pages_stating_relations=len({s["stated_on"] for s in self.statements}),
                    pages_in_relations=sum(bool(r["relations"]) for r in self.records.values()),body_links=body,untyped_links=untyped,
                    untyped_link_share=untyped/max(1,body), pages_with_generic_class=sum(r["page_class"] in parents and PREFIX+"kind" not in self.pages[p].frontmatter for p,r in self.records.items()),
                    pages_with_aliases=sum(bool(r["aliases"]) for r in self.records.values()),issues=dict(Counter(i["check"] for i in self.issues)))

    def show(self):
        if self.problems:
            self.require()
        data = dict(source=SOURCE,description=self.description,classes=list(self.classes.values()),predicates=list(self.predicates.values()))
        return dict(kind="ontology",enabled=self.enabled,ontology=data if self.enabled else None,
                    coverage=self.coverage() if self.enabled else None,issues=self.issues)

    def edit(self, page, record, inputs):
        self.require()
        changes = {}
        if all(inputs.get(k) is None for k in ("add","remove","kind","aliases")):
            raise ContractError("INVALID_INPUT","Supply add, remove, kind or aliases")
        relations = list(record.get(PREFIX+"relations", []))
        for entry in inputs.get("remove") or []:
            match = next((r for r in relations if r.get("predicate")==entry.get("predicate") and resolve_link(r["target"],page,self.pages)==resolve_link(entry.get("target",""),page,self.pages)),None)
            if not match:
                raise ContractError("NOT_STATED","No matching statement",{"stated":relations})
            relations.remove(match)
        known = {(s["subject"],s["predicate"],s["object"]):s["stated_on"] for s in self.statements
                 if s["stated_on"]!=page or s["origin"]=="field"}
        for r in relations:
            target = resolve_link(r["target"],page,self.pages)
            if r["predicate"] in self.terms and target:
                known[self.canonical(page,r["predicate"],target)] = page
        for entry in inputs.get("add") or []:
            if not isinstance(entry,dict) or entry.keys()-{"predicate","target","note","since"}:
                raise ContractError("INVALID_INPUT","Invalid relation keys. Quote a note containing a comma.")
            pred = entry.get("predicate")
            if not isinstance(pred,str) or pred not in self.terms:
                raise ContractError("UNKNOWN_PREDICATE","Unknown predicate",{"predicate":pred,"suggestions":difflib.get_close_matches(str(pred), self.terms),"allowed":sorted(self.terms)})
            term = self.predicates[self.terms[pred]]
            if term.get("deprecated"):
                raise ContractError("DEPRECATED_PREDICATE","Predicate deprecated",{"replaced_by":term.get("replaced_by")})
            raw = entry.get("target")
            try:
                target = resolve_link(raw,page,self.pages) or self.page(raw) if isinstance(raw,str) else None
            except ContractError as exc:
                raise ContractError("TARGET_NOT_FOUND","Unknown target",{"target":raw,**exc.details}) from exc
            if not target or target==page:
                raise ContractError("INVALID_INPUT","Invalid or self-referential target")
            triple = self.canonical(page,pred,target)
            if triple in known:
                raise ContractError("ALREADY_STATED","Relation already exists",{"stated_on":known[triple]})
            known[triple] = page
            item = {**entry,"target":"/"+target}
            if "note" in item:
                if not isinstance(item["note"],str):
                    raise ContractError("INVALID_INPUT","Expected a note string")
                item["note"] = " ".join(item["note"].split())
            relations.append(item)
        if inputs.get("add") is not None or inputs.get("remove") is not None:
            changes[PREFIX+"relations"] = relations or None
        kind = inputs.get("kind")
        if kind is not None:
            base = self.by_type.get(self.pages[page].type,"thing")
            allowed = sorted(k for k,v in self.classes.items() if not v.get("deprecated") and base in self.lineage(k))
            if kind and kind not in allowed:
                raise ContractError("UNKNOWN_KIND","Kind outside allowed classes",{"kind":kind,"allowed":allowed})
            changes[PREFIX+"kind"] = kind or None
        aliases = inputs.get("aliases")
        if aliases is not None:
            if not isinstance(aliases,list) or not all(isinstance(v,str) and v.strip() for v in aliases):
                raise ContractError("INVALID_INPUT","Expected a list of non-empty aliases")
            changes[PREFIX+"aliases"] = aliases or None
        return changes
