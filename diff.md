# 変更報告書 (Diff)

## 2026-11-22 抄録補完が最終提示まで届くか

モデル統合から予測結合を探す問いと技能の復習から間隔学習を探す問いを各1回実行した。各テーマで同一の OpenAlex 応答50件を補完なし・ありに渡し、候補の和集合を並べ替えて一度だけエージェント採点した。共通候補の点は固定し、既存の finalize_delegated_document で出力フロア0.35、fallbackなし、上限1本・3本を比較した。

予測結合は22→25候補、上限3本で同じ3本を同じ順で提示。技能の復習は21→24候補、上限3本で同じ1本を提示。上限1本でも各テーマの先頭は同じ。各3件の DOI 照会で計6件の抄録を回収できたが、今回の採点で最終提示に届いた追加論文は0件。予測結合で回収した主成分回帰論文の目的0.82×距離0.65＝0.533は分位閾値0.523を超えたが上位3本に及ばなかった。技能の復習で回収した3件はすべて固定出力フロア未満だった。

採点は単一評価者で、既知の予測結合論文を含む。利用先での効果は未評価。[候補別の照合・採点記録](docs/research/archive-gate-scores.json) の順位は収集順（0は不在）、点は目的の一致・仕組みの距離・構造の深さを百分率で記録した。

## 2026-11-22 DOI 自動補完と日本語の絞り込み

抄録補完を worktree の CLI・MCP の意味検索で試せるようにした。ホーム分野・資料種別の除外後に、抄録が欠ける上位候補の DOI を OpenAIRE で照合する。既定は無効。取得失敗時は既存の候補で続行する。

同一ページの予測結合の切り口で、対象候補3件を照会し3件の抄録が戻った。通常22候補、補完あり25候補。Elliott の論文は DOI 単独で別途抄録取得できたが、この回の照会上限には入らなかった。再生は `python -X utf8 scripts/archive_discovery_trial.py automatic focused`。

JST 提供の J-STAGE で「分散効果 記憶」を記事タイトル検索。上限各20件で J-STAGE 18件、OpenAlex 日本語17件、英語20件。和英題・DOI で10件が J-STAGE 側にのみ出現。うち DOI で OpenAlex に照合できたのは4件で、現行の資料種別を満たすのは W2332462943 の1件。追加10件に対する単独試験で同論文を目的0.71、仕組みの距離0.32と採点。既定出力フロア0.35に対し0.227で最終提示0件。DOI不一致の6件の別版探索と実利用時の評価は未検証。

## 2026-11-22 検証結果 — 外部の抄録と日本語での直接検索

1. RePEc の既知のページで DOI を照合し、Elliott の抄録を取得した。同じ OpenAlex 検索結果を2回 collect_track_b_from_spec に渡し、この1件の抄録だけを変えた。候補は22件から23件になり、対象は返却順で9番目。最終採点・DOI からのページ自動発見は未検証。
2. タイトル検索を各20件で打ち切り、OpenAlex の英語「spacing effect」・日本語「分散効果」と、JST 提供の J-STAGE の「分散効果」を比較した。DOI と正規化した和英題で照合し、J-STAGE の12件が OpenAlex の両リストに一致しなかった。専門外の同音同義表記も混じる。比較対象だった DOI 10.5265/jcogpsy.7.39 は全経路で上位20件外。J-STAGE で追加された DOI 10.4992/jjpsy.57.20 は、自由再生で学習とテストの環境を変えて分散効果を比較している。OpenAlex にも抄録つきで収録され、分類は Neuroscience。ほかの関連3件は DOI 指定で404であり、収録有無の確定には別名・題名照合が必要。[原論文・J-STAGE](https://www.jstage.jst.go.jp/article/jjpsy1926/57/1/57_1_20/_article/-char/ja/)

再実行はリポジトリ直下で `python -X utf8 scripts/archive_discovery_trial.py search replay`。公開検索の順位は実行時点で変わる。下記の初期案は保留。

## 2026-11-22 初期案 — 論文検索先の追加

**変更目的**　OpenAlex で取りこぼす論文から、テーマに応用できる別分野の手法を発見する。

**変更概要**　byserendipity の CLI と MCP で追加先を選べるようにする。arXiv は計算機科学・数学・物理のプレプリント、Europe PMC は生命科学・医学の文献を直接検索する。既定は OpenAlex。今回の変更は diff.md、task.md、Changelog.md の提案記録。

判断記録・過去のツールレビュー・実地調査台帳を arXiv、Europe PMC、Crossref で検索した。両レビューで直接検索は提案済み。既存の全文取得は候補が決まった後に動く。今回の追加対象は、各アーカイブで初めて見つけた論文を選別に渡す入口。[arXiv の検討](docs/archive/tool_reviews/arxiv_review.md) ／ [Europe PMC の検討](docs/archive/tool_reviews/pubmed_europepmc_review.md)

**確認方法**　同じ検索語・選別予算で OpenAlex 単独と追加時を比較する。DOI・アーカイブ ID で重複や版違いをまとめ、出典を残す。取得件数、追加先だけで拾った論文、そのうち既存の質ゲートを通り最終提示された論文を別々に数える。CLI と MCP の提示結果で出典リンクを確認する。追加先がタイムアウトしても取得済み候補を選別し、障害と正常な検索結果ゼロを区別する。

**既知の課題**　OpenAlex ID・分野分類を持たない論文が選別、履歴、次回の重複排除を通るか要検証。候補の純増と所要時間は未計測。plan.md §4.1 の収集元を拡張するため agent.md §5.2 に従い実装前の提案とした。

---

**開発エージェントは、作業完了後に必ずこのファイルを更新してください。**
レビュー担当者は、このファイルのみを見て変更内容を判断します。

---

## 1. 変更目的 (必須)

*   llm-evolve 2026-11-20 の型 3（bybridge）で、交差候補 60 件が視覚のベンチマーク（RESISC45・DTD・GTSRB・Cars・EuroSAT・SUN）と CLIP の bridge 経由の医療画像・農業・リモートセンシングで埋まり、収穫 0（`D:\dev\agents\reports\contra-survey\failures.md` 11-20、F-85 の 3 例目）。
*   model merging の論文は全部が同じベンチマーク一式で評価するので、データセットの bridge がシード共有数で先頭に並び、60 枠を先に使い切る。被引用は 1.7〜5 千で、上限の処方（F-85 (a)）では外れない。
*   走査の順を「被引用の小さい bridge から」にする opt-in を足し、データセット・基礎モデルの bridge は残りの枠だけを埋めるようにする（F-85-S）。
*   同じ 11-20 の型 1（byserendipity）で、ランダム行列の facet が 38 件中 CS（Signal Processing）26 件で home_converged と判定され、主題どおりの Mathematics 12 件ごと棄却された。近い段を狙う呼び手向けに、ホームの外だけを残す opt-in を足す（F-92）。

---

## 2. 変更概要 (必須)

*   変更ファイル: `src/pipeline/bridge_diagnostics.py`, `src/mcp_server.py`, `tests/test_small_bridges_first.py`（新規）, `src/pipeline/collect.py`, `tests/test_keep_converged_facets.py`（新規）, `scripts/bybridge_replay_cache.py`（新規）, `docs/field_observations_seihai.md`, `DECISION_LOG.md`, `Changelog.md`, `diff.md`, `task.md`
*   `small_bridges_first(pool, cited, keep_tail)`: プールを被引用の小さい順に安定ソート（同値はプール順・不明は群の最後・F-66 の語彙側だけの末尾は末尾のまま）。`render_small_bridges_first`: 診断の 1 行。
*   bybridge の引数 `bridge_order`（"pool" 既定／"small_first"）。被引用は生存確認で既に取っている値（F-85-I）を使うのでリクエストは増えない。既定の出力は不変（F-85 の大きさの行の括弧の文言だけ更新）。
*   byserendipity の引数 `keep_converged_facets`（既定 false）: home_converged の facet でもホーム Field の外のレコードは残す。既定は棄却のままで、警告の行に捨てたホーム外の件数を足す。
*   ハブ側: `D:\dev\agents\routines\llm-evolve-daily.md` の型 3 に `bridge_order:"small_first"`・`home_domain_preference:false`、型 1・2 に `keep_converged_facets: true` を足した（リポ外）。

---

## 3. 確認方法 (必須)

*   `python -m pytest tests/ -q` → 755 passed（新規 9 件）
*   byserendipity: 11-20 の型 1 と同じ引数で実 OpenAlex に再実行。既定 候補 36 件（facet [2] は棄却・警告にホーム外 12 件）→ opt-in 47 件（facet [2] が Mathematics 11 件）。
*   再生（実 OpenAlex を 1 回記録→同じページで引数違い）: `python scripts/bybridge_replay_cache.py . <dir> record` の後 `variants`。llm-evolve 11-20 の引数で、既定の再生は当夜の構成と一致。最小 bridge 5 千以上の候補 11 → 0、主題に沿う題（語での目安）1 → 6（small_first）→ 8（＋home_domain_preference:false）。

---

## 4. 既知の課題・リスク (必須)

*   数字は 1 テーマ・1 回、題の語での目安で、呼び手の採点ではない。効いたかは llm-evolve の次の型 3（金曜）の採点で見る。
*   入れ替わっても雑多な応用（IoT・眼科など）は残る。F-85 の「手法の利用者」は大きさに依らず起きる。
*   F-85-D は CS ホームだと数学・物理を後回しにする（同じ Physical Sciences）。既定は 12-01 頃の判定まで変えず、llm-evolve 側で切る。
*   seihai には効かない／測っていない（既定 "pool" のまま）。
*   F-92 で残るホーム外が主題の兄弟 Field の回もある（seihai の型）ので既定にしていない。llm-evolve で効いたかは次の型 1（月曜）の採点で見る。
