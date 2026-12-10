# FDA WL 11-24 재추출 중복 전수 점검 (2026-12-10)

12-10 검토 대기 판정(`findings_review_decisions_2026-12-10.json`, 적용 run 48549196581)에서 나온 "이미 판정된 서한이 다시 추출돼 새 행이 생겼다"를 전수로 본 결과와, 화면 중복을 정리할 절차.

## 원인

| 시각(UTC) | 무엇 | 결과 |
|---|---|---|
| 11-23 05:48~05:53 | `backfill_wl_violations_reextract` (수동 dispatch) | WL 231건 원문 본문 교체 |
| 11-24 04:03~04:32 | `backfill_wl_body_recovery --rebuild-body-start` | WL 235건 본문을 더 긴 정확한 본문으로 교체 |
| 11-24 06:17 | PR #1898 머지 — `raw_body_followup.py`(본문 교체 후속), PR #1899 — 옛 행 '대체됨' 숨김(migration 166) | 코드만 머지. **migration 166 은 운영 DB 에 적용되지 않음**(`supabase_migrations` 에 165·166·167 없음, `findings_supersessions` 없음) |
| 11-24 07:05 | `GRM FDA 483 OCR Recovery` 예약 실행 run 45345285900, recover-wl 잡의 `raw_body_followup.py --since-days 14 --apply --check --supersede` | 새 본문에만 있는 지적 **273행 삽입**(07:07:45~07:09:34). 숨김은 `supersede_unavailable: true` 경고만 내고 건너뜀 |
| 이후 | 자동 승격·번역 루프 | 273행 중 262행 accepted·번역 완료 → **옛 행과 새 행이 둘 다 공개** |

한 줄: 본문 재수집 후속이 "새 글 넣기"는 했는데 "옛 글 숨기기"는 migration 166 미적용이라 꺼진 채로 돌았다. 11-24 이후 같은 방식의 중복은 없다(문서별 포함 관계 대조 결과 11-24 07:07~07:10 묶음뿐). 매일 따라잡기는 최근 14일만 보므로 11-24 분은 이미 창 밖이다.

## 점검 방법 (운영 DB 읽기만)

- 대상: 11-24 07:07~07:10 에 들어간 WL 273행의 서한 문서(document_id)와, 그 문서의 이전 행.
- 판정: 옛 행 본문을 문장(`. ; :` 뒤 공백, 25자 이상)으로 나눠, 모든 문장이 같은 문서의 11-24 새 행(반려 제외) 중 하나에 그대로 들어 있으면 "중복(덮임)". 공백 차이는 무시.
- 반대 방향(새 행이 옛 행에 들어 있음)도 같은 방식으로 셌다. 12-10 판정 파일의 6건이 이 경우다.

## 결과

| 구분 | 건수 | 처리 |
|---|---|---|
| 검토 대기(needs_review)에 남은 같은 유형 | **0** | 12-10 판정 파일로 이미 처리(10행) |
| 이미 accepted·공개 중인 옛 행 — 문장이 전부 새 행에 있음(화면에 두 번 보임) | **185** | 아래 목록. 옛 행을 '대체됨'(166)으로 숨김 |
| 이미 accepted·공개 중인 옛 행 — 새 행에 없는 내용이 있음 | **6** | 숨기지 않음(아래 "덮이지 않은 6건") |
| 범위 밖(non_pharma)·반려 옛 행 | 화면에 안 보임 | 처리 없음 |

185건 모두 새 행(제목+본문)이 옛 행('Specifically…' 로 시작하는, 제목 없는 조각)을 포함하는 형태다. 새 행 262건은 전부 번역 완료·공개 중이라 옛 행을 숨겨도 그 서한 내용은 사이트에 남는다.

### 덮이지 않은 6건 (숨기면 내용이 사라짐 — 공개 유지)

| 옛 행 | document_id | 새 행에 없는 내용 |
|---|---|---|
| finding-7d32ea8b125f3e082325e54c | 26efca0e2a93 | 실험실 관리(211.160(b)) 미생물 규격·공정 밸리데이션·컨설턴트 권고 |
| finding-aa1f7c52eb5ef3663b6fdcea | 26efca0e2a93 | 배치 기록 미작성 위반 항목 |
| finding-671f82528b402b9ffd2dead0 | dff44add99b9 | 임상시험자 서한의 피험자별 위반 사례·회신 평가 |
| finding-5fba9580e0cc8ccd7bc78a66 | 671e7acfaf04 | 안정성 시험 프로토콜 문단 1개 |
| finding-924ffb923e4568f8863ce2f3 | d3245b6d058c | Misbranded Drug Violations 문단 |
| finding-db6c0805a92aaa093f2fb5ea | 3960d8fbceb8 | GLP 장비 가용성 위반 항목 전체 |

이 6건은 새 추출이 해당 항목을 놓쳤다는 뜻이기도 하다(추출 누락 후보). 이번 PR 은 숨김에서 빼는 것까지만 하고, 추출 누락 조사는 별도로 한다.

## 재발 방지 (이 PR 의 코드)

`raw_body_followup.plan_supersede` 는 원래 "새 글이 모두 정리·공개되면 옛 본문에만 남은 공개 행을 **전부** 숨긴다"였다. 그대로 166 을 적용하면 위 6건도 숨겨져 내용이 사라진다. 그래서 숨김 대상을 **문장이 모두 새 글에 들어 있는 옛 행**으로 좁혔다(`stale_covered`). 덮이지 않은 행은 숨기지 않고 보고서 `supersede_uncovered` 에 id 만 남긴다. 저장 단계에서 아무것도 자르지 않는다(읽고 비교만 한다).

## 적용 절차 (비서실 → 대표 승인)

1. 이 PR 머지(가드가 먼저 들어가야 한다 — 166 을 먼저 적용하면 매일 실행이 최근 14일 문서에서 덮이지 않은 옛 행까지 숨길 수 있다).
2. **미리보기**(쓰기 없음, 166 없어도 된다): `GRM FDA 483 OCR Recovery` 수동 실행 — `target=wl`, `wl_followup_changed_by=backfill_wl_%`, `apply=false`. 보고서에서 확인: `supersede_due` ≈ 185, `supersede_uncovered` 6건(위 표), `pending_insert` 0. 다르면 멈추고 보고.
3. **대표 승인 1** — migration `web/migrations/166_findings_superseded.sql` 적용(scope_status 에 `superseded` 추가, `findings_supersessions` 기록표, `grm_findings_supersede`/`grm_findings_unsupersede` 함수).
4. **대표 승인 2** — 2 와 같은 입력으로 `apply=true`. 숨긴 행은 `findings_supersessions` 에 이전 값이 남고 `grm_findings_unsupersede` 로 되돌릴 수 있다. review_status·번역 칸은 건드리지 않는다.

※ `GRM Findings Review Decide`(`findings_review_queue.py decide`)는 needs_review 행의 review_status 만 바꾼다(PATCH 가드 `review_status=eq.needs_review`). 이미 accepted 인 행이나 scope_status 는 다루지 못한다. 중복 185건은 위의 166 경로(되돌릴 수 있고 기록이 남음)가 맞아 decide 확장은 필요 없다.

## 숨김 대상 185건 (옛 행 → 그 문장을 모두 품은 새 행)

| # | 옛 행(숨김) | document_id | 업체 | 새 행 |
|---|---|---|---|---|
| 1 | finding-3c3e23f23752b0a1b5ee2a85 | 00fd66be0116 | Maria W. Greenwald, M.D. | finding-57273a892ec6dd2084272d09 finding-6699cebaba7bbcdf77eada60 |
| 2 | finding-30424426e0e07cea3fd86588 | 017ca2343914 | Roque Plast S.A. de C.V. | finding-91143b5d1cf637cfb1ac12df |
| 3 | finding-289a07510b673187147e497e | 09c87f9476bc | Grupo Yacana Mexico, S.A.S. de C.V. | finding-6e0dd0343c5be534287f3381 |
| 4 | finding-e5730b3515c364f7eb7e10c3 | 0b7892763961 | Alembic Pharmaceuticals Ltd. | finding-5daacdda99ab7c16b3adae9b |
| 5 | finding-6807cf59dcb3848b34e2a4db | 0e21d3d85d76 | Mobeen Mazhar, M.D. | finding-023018541fe31f51c6071ec8 finding-8f3502f655ed1417545eacfb |
| 6 | finding-306eb1620d109149223f7c33 | 0ea008bfea93 | Mukesh B. Chandre, M.D. | finding-90c38ad57f37edaeed6f253e |
| 7 | finding-4558710d0e654a337dd89dd0 | 0fdba7f30765 | Mehran Michael Bahrami, M.D. | finding-0060929db8438e5d71044894 finding-2f3d4d9283faf95497f2a38d |
| 8 | finding-be267deccfbb590c3f42c80c | 1043453de49a | Scope Health Inc | finding-8fab030236855922797d5715 |
| 9 | finding-d545e8a04451c7b5ac094e33 | 11a0fb1e43f0 | Dr. Thomas Balshi/Intilight | finding-138e39448b9ab73f4069e601 |
| 10 | finding-274316470a9c210515afa9c9 | 12245352f45c | Eli Lilly and Company | finding-4ba050ab8b2f74a4975f4ef0 |
| 11 | finding-b304dd1691d6f4c20d241b07 | 14a586738009 | Amazon.com, Inc. | finding-3eeb33f176ff67e1b72f80e7 |
| 12 | finding-d99f8a849de2ac4bbd3b1c4d | 14e1868b266e | Procter & Gamble Manufactura | finding-6722c34a7731e9bf2c928153 |
| 13 | finding-3bcb3e65a33a4d2d6e31cffa | 14e6dacd44d8 | Exela Pharma Sciences, LLC | finding-9a5daf5db73823b2f38d3546 |
| 14 | finding-a97d4b8fa625c476beff5678 | 1aa2dee1ebec | SkinPro | finding-e212fde74c494e031a59dde8 |
| 15 | finding-ac0d9e2990b7107c777fc15a | 1aac73b2966a | AriBio H&B Co., Ltd. | finding-1fd8c0f73631a03d00b99ba9 |
| 16 | finding-0f02cf318a52dc98d2380f01 | 1b4d89fcd7d2 | Walgreen Company | finding-78501839bab5df09a6106fe3 |
| 17 | finding-3cc63ce18c53f99271a5aaba | 1d83775f023b | Jose M. Carpio, M.D. | finding-44470b61103e128b12d05372 |
| 18 | finding-1b5e9fc651fb59e98adc71ea | 203da6c86700 | Discover Health, LLC | finding-73fcf5b8e75c6f68b79cfb6b |
| 19 | finding-0b287e905d4a0ef6a3dfbc3b | 2053596e020c | Novo Nordisk Inc. | finding-aa1699a37674e3d7ab975783 finding-b66fbb9a70286deaf77c26c3 |
| 20 | finding-b7b47af2109616b5bdf2212f | 214c84aa0e9a | Devalingam Mahalingam, M.D., Ph.D. | finding-6249b5e9f6ce8ef769406d97 |
| 21 | finding-e9b213dd6c10b21dc48711d8 | 25033b5b338b | TKTX Company | finding-ed888ffcb9d45c945b7940b4 |
| 22 | finding-3447c57c8c90320870a3ff4e | 256e31e8e41e | Julio R. Flamini, M.D. | finding-415c9aabad27f854ed6077ab |
| 23 | finding-18534491310dd5e163aeae9b | 29636bb655cb | Varigard, LLC | finding-55fe1bc36bb97f2bfc375f16 |
| 24 | finding-45aee791fdc0c133b4896783 | 29a528ab24ca | MYM Hidrominerales S.A. de C.V. | finding-08cb5fc40f47c4a4468b6dcf |
| 25 | finding-2139485e4d6684652dea05c0 | 29af664cf561 | New York State Psychiatric Institute IRB | finding-4b330f95fef4e1062212e893 finding-c94b71d4057e5693fd41c07c |
| 26 | finding-cab7cef154102e556e93f866 | 29bad1c887c4 | Native Salts LLC | finding-1a388c3c1e5ca48bcd78f092 |
| 27 | finding-249f463e4075e121aaed1bc9 | 2bf15ab8e206 | Prodose, Inc. | finding-329d70c6bf1c7c020f7db33c |
| 28 | finding-623f3e3762f7566c86794bff | 2c86c053421e | Novid Group, Inc. | finding-d053024c1840e152b5d77cfa |
| 29 | finding-2e9424f812e659d86bfac715 | 2f5bd57485d1 | Ultimark Products | finding-6d132e2ab638e85122361e95 |
| 30 | finding-f525c2c9df2ce2479601353d | 2f80413eb716 | Bionateo Sp. z.o.o. | finding-c67944af7079034a206e1d10 |
| 31 | finding-2ba9b2956f100f1fee1c31b1 | 324cddff9f4c | Laboratorio Pharma International SRL | finding-019e771ed036ddcbf10d9159 finding-316764b60dea649b086edaf3 finding-bb30ed373d0d7d9ce3e0ae58 |
| 32 | finding-6e861320786e2a33a8505208 | 3368610c02a5 | AMBI Enterprises LLC | finding-1fa17d0f49d3eaed41ec9c14 |
| 33 | finding-7346be6e0f633c7a8f84e435 | 33f58f6a6a35 | Ralph A. DeFronzo, M.D. | finding-290143c45d4dcb54ec80d9cb |
| 34 | finding-8a9d0a099a11dc3eb5c9f2b1 | 343cd112aaab | Kingdom Harvest | finding-f6c5dce62cb20c9cb789473b |
| 35 | finding-c745ebee65d44d01d2e0df4e | 354926a78b62 | Indelicare DBA INKEEZE | finding-f17a7d6e77ab8d416ef73860 |
| 36 | finding-2979e9ae6c29ca5a51c074f8 | 35cf1014770d | Furley Bioextracts SDN BHD | finding-12ec7ff45f768bdf2d3a5992 |
| 37 | finding-23bd72a2efdfff32b189a4a0 | 36686c2620ae | ECI Pharmaceuticals, LLC | finding-242f653dea2cb6a650b8a4ba |
| 38 | finding-72a8a2d9c5eb157fdbeeedc4 | 3886ba51c08f | Musclepower Enterprise Ltd. | finding-f3f97d22fac440c819a26a16 |
| 39 | finding-d5aa2333cd5f19b99acf1dfc | 3a2eb9c5de6a | Eli Lilly and Company | finding-891a4a8bcb5f2c2a3e3d7b18 |
| 40 | finding-cf36063b6a2cdf7789047392 | 3dcc53a38184 | Vasyl Melnyk, M.D. | finding-175d7288d695d2edd080ede8 |
| 41 | finding-38c939d8933af3de600e4779 | 3e8607aa1cf0 | Simex Logistics S.A. de C.V. | finding-6044ac5a71f776d3d04cf9bc |
| 42 | finding-49e3ca6a2f815f65c97e2e99 | 3e97167398d4 | Sambrosa Care Inc. | finding-209ff75ad7bca9c78f81b365 |
| 43 | finding-932894523831cb83a8f4e711 | 3eadf2e1f43a | Imprimis Rx LLC | finding-c79b9c300cdbd682bb6d51ef |
| 44 | finding-0ca417af9fdfd91d6ebfaaaf | 3eb43a76735f | Randy J. Epstein, M.D. | finding-331454b36e3d718183e559dc finding-b398f6bfdd1f2a978fba415e |
| 45 | finding-0e1a7249609b1c85569a3949 | 40417f0b8604 | Albek de Mexico S.A. de C.V. | finding-0ef449882548025906e70578 |
| 46 | finding-2d20a75c2694997b46e8cade | 413af81e009f | Incredible Products, SA de CV | finding-452d72d1c354e4f9a193fb2c |
| 47 | finding-22b9e428358ab24ce3d7af6f | 434169e057b8 | Medical Mega | finding-20c52c05b7c36f43e4e58f7a |
| 48 | finding-46968dba06f669ebadf5edb2 | 45491c48d7d2 | RAAS Nutritionals, LLC | finding-a7dd8822e3e45109b110e0dd |
| 49 | finding-005ef04c96b36bd8d834d6d7 | 4694db0aad24 | Anish S. Shah, M.D. | finding-2fd4505a2bc754402933d473 |
| 50 | finding-4df224ef552e586a3b2e6470 | 4747a524a6d6 | ISOThrive, Inc. | finding-b8a81ebb5e3e817c9638e267 |
| 51 | finding-5cb6b29b89775fabf175ce98 | 499e4da75f54 | DDI Multinacional S.A. de C.V. | finding-8909f78fb0c41cc79c9b679e |
| 52 | finding-4eb3257de5e9da64c02b777b | 4b73614b7067 | Melcare Biomedical Pty Ltd | finding-7f3d3ab8e6dff4becc2f5eb6 |
| 53 | finding-2d4412f8ac7c7136aad1d9b4 | 4c2b6694dfdb | Ammonia Sport Inc. | finding-3cbeb2315733737a0215d110 |
| 54 | finding-16cc82322e83af946a4b9aa4 | 4c9811ead8a6 | Plasticos Las Palmas, S.A. de C.V | finding-68a3f9c455cc0beb6dd2a4be |
| 55 | finding-dbcfeddb63b931842432b32a | 4cfc635786b5 | Shoplet | finding-78c5c6e830daae21885b501f |
| 56 | finding-0f3cd8c8b4aaf67ad058823b | 4e35c2e83404 | MB Solutions, LLC/BioSpectrum CBD | finding-1f96cb738a5f7d1093b89c10 |
| 57 | finding-273a71c73d98d71457868ac3 | 50def2a5f76a | Evelyn Lopez-Brignoni, M.D. | finding-3ca221070338036f57334bc1 |
| 58 | finding-0546d7db9567da870cd95b70 | 51e5f2c67005 | Eli Lilly and Company | finding-d19c617519f8485175e55b0a |
| 59 | finding-cc6567d1e4476a0d07575daf | 54035ab910e3 | Adarsh Daswani, M.D. | finding-3ef6a7b7b976ef87f3ca765e |
| 60 | finding-49dcc383c113da97b8ce19ae | 55d7211b66c9 | TKTX Numb Store | finding-1b6ee0f1b43188d8e37a08f6 |
| 61 | finding-cf7004cba2e6d8a8d26f5b12 | 57bb9c517850 | Antonio E. Blanco, M.D. | finding-7121ac99a7af66dc8f4a8f30 finding-e1a64b3b99061c60f9025c44 finding-f2fb3dd68c75da6b66478408 |
| 62 | finding-f3bb4412d68b6c6ff6a0d644 | 57d8331bf67f | ATLRx, Inc. | finding-7d1ae9079d73a73aa1fe8c1a |
| 63 | finding-e4a6d8067ac9771fb51cb718 | 583d5398624d | C&G Laboratorios SA de CV | finding-7829e51bb0b4dbe8cb28b497 |
| 64 | finding-e9178fab156d29d12fa33555 | 58868fc98315 | Smitha C. Reddy, M.D. | finding-af309beda84d0c5994c87635 |
| 65 | finding-364c0f6e5bbf884cfda7858f | 5a308c7a6a6b | Innovative Formulations, LLC | finding-7d296f9a0556efa6bb89f065 |
| 66 | finding-58d21eb22a13a71b250f0160 | 5bfaa51cd749 | Laboratorios Jaloma S.A. de C.V. | finding-c6bc23a3ed719ed30599f9ed |
| 67 | finding-372278a07607f44994680c35 | 5f27c3276af4 | Thomas Brunner Hygiene GmbH | finding-9e285f8fbdac9df45ac1c55a |
| 68 | finding-7b51e6ae7369978088d491ee | 5f56145e147c | CofixRx, LLC | finding-3b5b4d1041796984cd37520f |
| 69 | finding-05c48479123b24372f999160 | 60821fdc2f0d | Media Networks Sydney Pty Limited | finding-766fcf641e301467fe17044b |
| 70 | finding-5bed4b9e5edb0562df60a1fb | 618562b87b55 | Sudesan Temizlik Urunleri | finding-20051e254ba2e082d38ff07a finding-23268734fdc2c64700517a91 finding-80d22481d220aa0107267d85 |
| 71 | finding-1aa91d302fe6c5334cfd0f79 | 65a723a69c84 | Ardil Comercial S.R.L. | finding-a5029114bc8c89a5c1225689 |
| 72 | finding-ea4f5ab5320cf9f4eb1e9ab7 | 65b7c6374f3b | GuangZhou YouXing Cosmetic Co., Ltd | finding-fd1a8e5d84d2166045cb1867 |
| 73 | finding-e1d80722d33386aa182605a6 | 6659c1a51f67 | Kaleido Biosciences, Inc. | finding-0c6dd6ff61c14c61e42585dc |
| 74 | finding-a808366a3b875e9235e5f328 | 6675efde6aa4 | Skull Smash LLC | finding-9ca37c1b79df8023e0527b0f |
| 75 | finding-5c1c8deeafe6c799b2dea4d7 | 668b4e0e0248 | K. Boeun Pharmaceutical Co., Ltd. | finding-28510e18f829a046a82239fa finding-b41a39c410becbde886f249c |
| 76 | finding-72641210a1e837c9df2795e1 | 6894a7473521 | American Behavioral Research Institute | finding-5d4a523ff6fec6d3ca8077c0 |
| 77 | finding-8e77cf1f895ebbbfbd81f8c5 | 6d23bb619a70 | Nose Slap LLC | finding-ad0e09828b950b22b109ff25 |
| 78 | finding-ea3b064b5660e7619e7157cb | 6f95efab6dc2 | True Earth Health Products, LLC | finding-5cfc338492ced964821c7d77 |
| 79 | finding-fd1e57afd963ac3f922fbc59 | 717d6c00b363 | Mark S. Dacey, M.D. | finding-9d6977ac0f394216a48c11d7 |
| 80 | finding-b52236c4e9bf0a5b6cfc3599 | 7421edf22cdb | TKTX USA | finding-a51a389808d63e1a734373b2 |
| 81 | finding-6990ae59d68b7c82b0f2e2a1 | 74680a6eb487 | Sck Zeta Dis Ticaret | finding-cee880fe757e75d5889c935e |
| 82 | finding-edc4228526cedff804380ecd | 7644cd467dc1 | Maria E. De La Torre Silva, M.D. | finding-8da82aa6ebef91900be873ff finding-aa3ba7364f303fd2a6fe3cf5 |
| 83 | finding-5bf39a8c119de96b9a3ba3fb | 775af86520d1 | Hou Fu Biotech - Jiangsu Co., Ltd | finding-9ddeea66cc1fece764ab3e92 |
| 84 | finding-7bbd8ee1d78259a710efcfa0 | 77f60322f0da | David M. Lubeck, M.D. | finding-bea483a651b151d69ab57182 |
| 85 | finding-64b4668ccc92c3d2d69a5fe0 | 78494304591a | Strategia Project Management, Inc. | finding-3164bac0644e86a5837d0e9d |
| 86 | finding-c1f035d0db32ab008c13bf0c | 7a1396863214 | Pratik Doshi, M.D. | finding-0959a2facbaf5a0c1fa16440 |
| 87 | finding-d42a3c8dd6a8ddd8306c6966 | 7bbc597fce24 | Disinfect & Shield | finding-a10369d0e7068381fb79cf54 |
| 88 | finding-13d2edb5aa499bf16c758c6c | 7c1c11eba29a | Biotek India | finding-9ad0d6a5ab3f560a00355004 |
| 89 | finding-c29add32e4e53e6f14ac2ff9 | 7c65029556b3 | DEPQ Internacional | finding-29def6f70b67a72ae4a0c6c1 |
| 90 | finding-db2aa96dc19ca10ecd5eeab8 | 7e35012f0582 | Inovaker Lab S.A. de C.V. | finding-c8e19590cb09c6cee02a4481 |
| 91 | finding-79f8a475a25f6fb8e268a99e | 7e8308374432 | Naseem A. Jaffrani, M.D. | finding-36a8a31ecb3f952087ddc5fd finding-fcb5a9250dcfcb33c821251c |
| 92 | finding-347a8705c3dca78e0d1ddb69 | 7f7988fb3f50 | Botanicals Internacional S.A. de C.V. | finding-bb67f5b6548f4eb7c95e67e5 |
| 93 | finding-08f2eaced20b97a6c9c18d40 | 7f9fb4398762 | Ward Smelling Salts | finding-54cfdefe3b04fb1f87a7478e |
| 94 | finding-e3ed6b9b23802181d08d1018 | 81a12f91cf6c | ECI Pharmaceuticals, LLC | finding-58020875e6a9ed4bec8066ce |
| 95 | finding-75b4252808e707b05061cfa3 | 8309cd831128 | LCC Ltd. | finding-4a5cdaf43d0967934f220ace finding-80b58aa9e27b831aac8050a4 |
| 96 | finding-d10b00ebad6cac07aa33ae67 | 832d3792d04a | Maquiladora Miniara SA de CV | finding-ef5731e95c021121d638f7ab |
| 97 | finding-bf87d6087ecfcced3b95b2f0 | 8422f7f929f2 | Jeffrey W. Taub, M.D. | finding-93c2d56f6dbd8a27746bec5e finding-dd82f3f0629f3d6ae4d9bf4b |
| 98 | finding-4839c596d6dd972db1402515 | 843497d59e11 | AAA Cosmetica, SA de CV | finding-ae3916a15051deec6fab4484 |
| 99 | finding-54bf3c5a5aa6bb3dacf204ab | 858808755e04 | Guangdong Kemei Pharmaceutical Technology | finding-ce2924eaf3f42beea944e32e |
| 100 | finding-580b2028c85bf135f8299d9c | 8793bafad9dc | Elements Brands Inc. | finding-f4dfde33e1914523f0da4800 |
| 101 | finding-8932cec72b39981ca2a80d4b | 885cf34e11bb | International Laboratories Corp. Ltd. | finding-7ab96e0443d88bb03f29a991 finding-88ecd092135cdfc31a3aab50 |
| 102 | finding-b0207d5a268837c71a7de45a | 8964cc7b373e | Revitalize Energy, Inc. | finding-6b9d4937ca4ca612ef5ec882 |
| 103 | finding-baad32d3a211753cca86f577 | 8b652bcbb689 | Bret R. Rutherford, M.D. | finding-131f349f1c14e2f88142208c |
| 104 | finding-13142b5a705b1029e2d7fc27 | 8c60ea7e77bf | McConnell Labs Inc. | finding-0c5158aef7f3c672c51a6458 finding-86ca04e6dc152c1c0d90019a finding-8891e4a5fc0f569d7ef27321 |
| 105 | finding-cfe04bbbe0a14549a5ba865e | 8d8119f1ad86 | Neoteric Cosmetics, Incorporated | finding-3b8f63a4652271efaf60f7a9 |
| 106 | finding-3a9efc4aa064706cf2292c7d | 8d9e08987c4a | Peter Michael, M.D. | finding-2782e9203812a8e12a9de00c |
| 107 | finding-389dea0291f92d887ba858f3 | 8f8e03f5820d | Tropicosmeticos SA de CV | finding-4bd9f77b2d5831c641f17da8 |
| 108 | finding-13fcc5856fc29c11bf395d2e | 91b3bbdb3bb1 | Guangzhou Shiruoni Cosmetics Co., Ltd | finding-1776c571de79898d7bdc4e34 |
| 109 | finding-02cee505536ca119ffdab4f4 | 91d274f148f8 | Sprout Pharmaceuticals, Inc. | finding-a388a84f0f1d506580c5f17c |
| 110 | finding-786980707536579dae2217e2 | 927d613833f2 | Tyrone L. McCall, M.D. | finding-695b083c5e7b9a6dbc351e06 |
| 111 | finding-52d7234a0b7b713751840c72 | 961eb4956342 | Grimann S.A. de C.V. | finding-e03f9f73ddd10f292fa4d5fb |
| 112 | finding-a8f9fcc970b7ba4dac24cb97 | 9bf2d4be440c | Covalent Medical | finding-35f17d50f15fe3dca85a39ec |
| 113 | finding-68975fd0a9662aa644aebf5a | 9da936ec4d6d | Genesis Partnership Company SA | finding-628d1dc70deb40ad393898a5 |
| 114 | finding-61866ce3e469b429d4e860bf | 9e0b37a079b9 | Sarfez Pharmaceuticals, Inc. | finding-ec59c3a2b187306087a375a0 |
| 115 | finding-a0857ace2f73a056c51d29c3 | 9ea107a498a7 | Kevin R. Bender, M.D. | finding-224af1a3317e50932230385b |
| 116 | finding-f39fd75c76664502858692b5 | 9ebd8e2fe36b | Confer With | finding-b5da38416c701d2ed50d3ef2 |
| 117 | finding-d54894337eee49215c2f10ee | 9f4baf4fe539 | M & M Beauty and Wellness, LLC | finding-8a701dc7d21944a642c66f39 |
| 118 | finding-ad7e86f4c6a7addab83b87dc | 9fb5f537016e | Richard W. Foltin, Ph.D. | finding-c5493ba88603863a565c932b |
| 119 | finding-f2164f3b47c6f98a18018c93 | a0fe39743f31 | Clinical Formula LLC | finding-c305bcb7b9c267d01d919354 |
| 120 | finding-f1963e358ca25cfe3b8afd6b | a14da7f01c4a | Notarika, S.A. de C.V. | finding-bb77b602ddb7c39178f50ec4 |
| 121 | finding-e695939ea08580c6a285efff | a4a4567ac4cc | Global Life Technologies Corp. | finding-9809c5e0c649d347e8e4ec29 |
| 122 | finding-37223d9517789d312180b762 | a5e318fd1df4 | Yara Elena De La Garza Perez Nieto | finding-2698260c74023a4617796446 |
| 123 | finding-fd258ea492a2e5aadca8afae | a866018f2105 | BGP, LLC | finding-7f573db24d5b30c0b35f1d8a |
| 124 | finding-0a27db8ab5a74bbdc53da684 | a8b2c94c0dfe | Ignacio Reyes Gonzalez | finding-a824021118d7fda162bd1ebc |
| 125 | finding-9706a3c57b2c79038591f49f | a9e8e432a40b | Angela M. Stupi, M.D. | finding-5cb89dc235b5852be24b39d9 |
| 126 | finding-d5271b603591d3862bd4753f | ab9a33bfe6c6 | Industrias Cklass S. de R.L. de C.V. | finding-74dfc1ad0e85306f81069755 |
| 127 | finding-8524d7b2b7cb45359fb11ac2 | ad2bd63f13c7 | Asesores en Mantenimiento Hidraulico | finding-94271e42a1f07f090fd190cc |
| 128 | finding-e4ff86ea5192073e7d684f11 | ad6b0ac1c7d1 | Nana Barseghian, M.D. | finding-0f0aba0aa56a68805dba0845 |
| 129 | finding-f57909ed56d0319cd3a510e6 | aee174b353dc | Grupo Plast-Y-Kosas, SA de CV | finding-1e3bd2d8695e665127d6b68d |
| 130 | finding-865533131fc774b905b7d48f | aefe6bca04eb | Neoingenium Labs, SA de CV | finding-170785a7f2e29da43a28a3b4 |
| 131 | finding-0973f50d260a898a217e5293 | af3018476479 | Skin PS Brands | finding-76a6c1de803837d6c64a6649 |
| 132 | finding-12eb5cffbdf6979a16d5dfa0 | afdea7f3ff08 | Center For Immunology Science, LLC | finding-123bc58bf25e5f9412222da8 |
| 133 | finding-c596a32af2c9555ec00b11fa | b08051931ec0 | Ismar Soluciones Dinámicas | finding-c28b6224a55b208ccc8a4d71 |
| 134 | finding-96e87c8944dda614ac30c45f | b1ae86a6156e | Unit Dose Services, LLC | finding-bccc4aee02511805e16fc172 |
| 135 | finding-fead8b512abca0b8fda50800 | b224eaa5f3eb | HIS Enterprise Inc | finding-2ed90a338dfb6d92f0066516 |
| 136 | finding-904a61bd05d044e9234c108f | b24579379b69 | Guangzhou Zhongkebaishi Health Industry | finding-8a22281968072eb6bbb527a9 |
| 137 | finding-d69fbacf072c88a69f76902e | b29a0f0a0111 | Sourav K. Mishra, M.D. | finding-974feaca25500dc4ba2bf1c7 finding-e473304c6d957279292a2b45 |
| 138 | finding-a9649866721d0a7eafeda5b5 | b3b05b96565f | Distribuidora Lagunera del Norte | finding-fbf64039707b8c262322e7d8 |
| 139 | finding-ae13b26c5dd9254f3c0a6f55 | b69e39855a5b | EyeTech One, LLC | finding-f843ecaeffbd88379f45a3e4 |
| 140 | finding-c12148321d2692384217dbae | b6bddb4e1810 | Kleenhanz, LLC | finding-b04728eabb2ccf44698ffed0 |
| 141 | finding-24af919404ffe8e57794f790 | b98db4e3cb82 | Thea Pharma, Inc. | finding-7038b1293962d795b486e86c |
| 142 | finding-bff1eab7cc44c2939e8c8fcd | ba71f821b085 | RiteAid Corporation | finding-83eb23ef896e4a3e8f067022 |
| 143 | finding-0a083e3bc9f9680fb4cc0ed3 | bae9f98fb830 | Mark J. Savant, M.D | finding-1a19bc55d780f5043e77ea40 finding-9c6dd3656f8f54d67f7ce4f4 |
| 144 | finding-17a72ed975a278602f9cc683 | bdd598456b50 | Maria A. Carballosa, M.D. | finding-13e8ef62de887853ddaab3cb |
| 145 | finding-649ffd83b1ba87dc2065b85f | c1c866473453 | TKTX Numbing Cream USA | finding-925302bc489ec5498d7ef9c0 |
| 146 | finding-54d8d7dcdf3ccacaddd47792 | c63662bf405d | ImmunityBio, Inc. | finding-2dc874253e9a31a6677edd13 |
| 147 | finding-04afe99864e47fcdfcf4ea55 | c7789c26c11f | Covalon Technologies Inc. | finding-ecf5fc6b4384c04c5c131ef3 |
| 148 | finding-eacc75e806445948e82bcf2d | c9ac1515fe4d | Chengdu Innovation Pharmaceutical Co. | finding-fe81a37871826effa4fa26dc |
| 149 | finding-45d49eb9e6c80152ce78cc18 | ca85ca15c666 | PurePurge Inc. | finding-17779e32abe2f1806b4c9520 |
| 150 | finding-e9b2881807512e72c515e966 | cbe04df296e7 | Sabine S. Hazan, M.D. | finding-1993512e93417daf3bbfdb99 |
| 151 | finding-17e014cdd4a1353d095f455c | cd8bd1fe1024 | Halodine, LLC | finding-07980a16cc6cd0b22370bedd |
| 152 | finding-4664f09dab9fd6a95884b867 | cf472bfea2cc | Viraldine, LLC | finding-51db0961a3238db6535b2e40 |
| 153 | finding-8a4b7336af393040abf09244 | cf47423b8308 | AcelRx Pharmaceuticals, Inc. | finding-f2e0d518592ee50e6517e79f |
| 154 | finding-9c475425800af6ef3a9a7f2c | cfd343545256 | RPK Pharmaceuticals Inc. | finding-1a705014aa6d814d4515e441 |
| 155 | finding-53058c00d5471f812270de31 | d073bb87938f | Luis Javier Pena-Hernandez, M.D. | finding-5d492a5d9733a0accae5f185 finding-b0e422fed0db894c0003eee1 |
| 156 | finding-4bd7ab7129452b6a3ffc44f4 | d253d2f13b5e | DongBang Cosmetics Co., Ltd. | finding-9bbe863ddee4f9f5e475cc4f |
| 157 | finding-56034838a1857e7092423412 | d29d2f12e51d | Guangzhou Minghui Cosmetics Co., Ltd. | finding-7bc9ce05bce9759cbffd55dd |
| 158 | finding-a3a6b1378c4639e68a9627c9 | d414d2e0bf94 | Genomma Lab USA, Inc. | finding-579df3b29119df4118a9481d |
| 159 | finding-1d57c3cbcc1e0f5c50b7eded | d886ef4ad204 | Purushothaman Damodara Kumaran, M.D. | finding-a3b6ff7fe541312eb701798d |
| 160 | finding-b273d1348d644d57e18f9ab8 | d8e02bc95118 | Noticias Mexico Hoy Grupo Multimedia | finding-c4bf9f6444446d1f32facf9b |
| 161 | finding-00396e6b3a12cb511a822a74 | dad1c6533db4 | Precision Analitica Integral | finding-2106ad629e066416a111e2ec |
| 162 | finding-66ba59f4986ca678ee948028 | dc806ab960ed | BPI Labs, LLC | finding-9d8edae714a552e48d9d9bf7 |
| 163 | finding-fc44ce47f001fba3d7496713 | dc997920fa12 | Ehsan Sadri, M.D. | finding-950aaf448d7355c2c9353837 |
| 164 | finding-3b5a2165b5eca4f95fc8b0d8 | ddf104e0eddb | Skin Authority, L.L.C. | finding-69a41934d044b154d0e63ae5 |
| 165 | finding-0dbc1b661ede53f3cd509140 | e139dfd6178b | Sky Bank Media, LLC | finding-a72ff0b2cd6c5590b7f80dda |
| 166 | finding-ba484c9aaefd866566b9eaf1 | e227ff7b4309 | Angela D. Ritter, M.D. | finding-95f1202cb72be57afe36c5ae |
| 167 | finding-e8eb47cfd9e81e2914163b51 | e4143d275109 | DMM Vission, S.A. de C.V. | finding-82938d7faa6248dec4b1197a |
| 168 | finding-f71d1c59eda66ab446e266aa | e47a27031ec0 | Limpo Quimicos, SA de CV | finding-198e8b5915367a02ae5183c5 |
| 169 | finding-e535c29c0c3d4275a8d95c35 | e52f3e2cbc8a | Novo Nordisk Inc. | finding-a43a4990fb0260d45e68a206 |
| 170 | finding-bb3bcc7bcf7793d4a7189655 | e6668fe6d22d | Han C. Phan, M.D. | finding-29d9b82c61468013d188ad69 |
| 171 | finding-0e6f6968ff7fd11ffc504272 | e729afcc220e | Save Rite Medical | finding-14220337d8244c276381af08 |
| 172 | finding-0ac31aa4afeb82634d00c17b | e76624531df2 | Jose Miguel Gutierrez Salas | finding-a8b853cd7d559c3e09cecfdb |
| 173 | finding-fae192b093ca7ec37b45717d | ec2f521e348f | Platinum Biologics LLC | finding-af64c4df4fb0ea60631e1ae1 |
| 174 | finding-3f256c04acbfbbbc2c3a0349 | ee585e711266 | Purushothaman Damodara Kumaran, M.D. | finding-d0f4cd7d3445a3ac6820d0d8 |
| 175 | finding-52bc403b74859d21d032886d | f183e55be2f4 | Sinsin Pharmaceutical Co., Ltd. | finding-f06abd8d964b12f2de31a5f3 |
| 176 | finding-97ea5ac553b32d481b9493f7 | f1ee51b06932 | Spirochaete Research Labs, LLC | finding-a046ff998cb5e56a8356a802 |
| 177 | finding-516ea15e4a4549aa107eb114 | f2bdf071019d | Joseph A. Zadra, M.D. | finding-aad13766bfe9fb29e56e04ab |
| 178 | finding-cf83e028151e98f96ba33687 | f42397b04b5a | Healthy Foods & Nutrition Lab de Mexico | finding-ff1acf0f5e8587fd9e6b2566 |
| 179 | finding-0bd6db9993a0baad858e055a | f4333ad1e561 | East Fork Cultivars | finding-c368a0c2b0ccd1197127db17 |
| 180 | finding-d648201c4f8cc9fe2f2abb62 | f5825c5d8030 | Prodrome Sciences USA, LLC | finding-0f0ac26982b3172991c2bddd |
| 181 | finding-8822a7ce308dcc311cb962a8 | f75688390adb | Gaza Proveedora De Servicios | finding-4235810cf96183453cecde73 |
| 182 | finding-698f80d8927b26fee54f25a9 | f82f74a0662c | Marco Antonio Rodriguez Fierro | finding-ba3a8f1f1b0eb6dfec1db2b1 |
| 183 | finding-6fd5f787b725f4386bc531e4 | fc5e747dbeb7 | Shirish M. Gadgeel, M.D. | finding-331b248d64eb73d248c8ac81 finding-a356c008b23a42d4ac95ad2d |
| 184 | finding-c9bcbeeb88614741251f6eb1 | fec572ec32bc | Nantong Furuida Packaging Products Co. | finding-8a9d63677eedee02a1634112 |
| 185 | finding-d5cddc262d1bd85b3a98728e | ffeef3054853 | Pamela K. Den Besten, DDS, MS | finding-2b63f0c177c781c27c5c00a5 |

## 할 일 B — 처방 없이 판 온라인 업체 서한의 범위 판정

| 행 | 업체 | 지금 | 맞는 값 | 근거 |
|---|---|---|---|---|
| finding-5c6a330787a3a2ef6f5b8a6f | Ivermectin24h.com (CDER 발신, 2022-02-25) | accepted · **non_pharma** | **ok** | 처방 없이 전문의약품(ivermectin·hydroxychloroquine) 판매 = FD&C Act 301(k) misbranding. 같은 서한 다른 행(finding-879e1325d8a5e006e1daf4c3)은 ok, 'without a prescription' 을 담은 WL 행 61건 중 60건이 ok |

틀린 이유: 범위 분류 함수 `grm_classify_wl_scope`(migration 081)가 ① 의약품 신호 목록에서 아무것도 못 찾았고(이 서한의 말은 'prescription drug'·'misbranded'인데 ① 에 없음), ② 비제약 신호 `\yfood\y` 가 서명란의 기관명 "**Food** and Drug Administration" 에 걸렸다. 11-24 새 본문 기준으로 새 행이 삽입될 때(트리거는 insert 때만 계산) 이렇게 판정됐다.

같은 패턴(기관명·법률명을 빼면 ok 로 바뀌는 non_pharma 문서)을 WL 전체에서 찾으면 위 1건 외에 accepted 3건이 더 있다. 서한 내용을 사람이 확인한 뒤 정할 일이라 이번 적용 SQL 에는 넣지 않았다:

| 행 | 업체 | 메모 |
|---|---|---|
| finding-23b9f172e178479dc85a636f | Glicerinas Industriales, S.A. de C.V. | 의약품용 글리세린 제조소 실사 거부(501(j)) — 의약품 범위로 보임 |
| finding-902c060fdd47f13d3d7a1f3c | Media Networks Sydney Pty. Limited | 실사 지연·거부(501(j)) — 제품 종류 확인 필요 |
| finding-4d4e9939666526663530e935 | North American Hirudin Biotech Products Inc. | 거머리 유래 제품 — 의약품/기기 여부 확인 필요 |

적용 SQL 초안: `docs/findings_scope_fix_2026-12-10.sql`(대표 승인 전 실행 금지). 분류 함수 자체의 수리(기관명·법률명을 ② 대조에서 빼기)는 WL 전체 재판정 migration 이 필요해 별도 작업으로 둔다.

## 후속 3건 (12-10 숨김 적용 뒤 — run 48563571184 이후)

운영 DB 는 읽기만 했다. 아래 적용은 모두 대표 승인 뒤 비서실이 한다.

### 1. Exela 중복 — 번호 경계 누락(추출기 수리)

- 화면의 긴 행 `finding-9a5daf5db73823b2f38d3546`(10,598자)은 '서한 전체'가 아니라 **항목 1+항목 2+B절 머리가 붙은 덩어리**다. 항목 1 끝 회신 요구 글머리표가 마침표 없이 "… other remediations 2. Your firm failed to …" 로 이어져 `2.` 가 경계(". " ") " ": ")로 인정되지 않았다.
- 옛 행 `finding-3bcb3e65a33a4d2d6e31cffa`(211.192, 224자)는 B절(503B) 항목 3 이다. 서한이 211.192 를 두 절에서 따로 인용하므로 **중복이 아니라 정당한 별개 행**이다 — 숨기지 않는다.
- 수리(`findings_extractors._wl_numbered_anchors`): 앞이 공백·글자/숫자이고, 번호가 직전 앵커+1 이고, 위반 표제 문형("Your firm …"·"Failure to …" 등)으로 시작할 때만 앵커로 더 인정. FDA 정형 하위 목록("; 2. Providing a …")·날짜 숫자는 여전히 앵커 아님.
- 같은 패턴(직전+1 번호가 마침표 없이 위반 표제로 시작) WL 본문: **47서한**(운영 DB 정규식 집계, 근사).

### 2. 'Food' 오분류 — migration 182

- `grm_classify_wl_scope` ② 대조에서 기관명·법률명(Food and Drug Administration · Commissioner of Food and Drugs · (Federal) Food, Drug, and Cosmetic Act)을 지우고 본다. ⓪·⓪′·①·③ 불변.
- dry(전 WL 행, superseded 제외): 규칙으로 바뀌는 행 **4** — Amgen 반려 2행(non_pharma→ok, 공개 변화 없음) · Ivermectin24h 2행(이미 ok). 소급 UPDATE 는 "종전 규칙 결과 그대로인 행"만이라 **2행**, 공개 화면 변화 0.
- 후보 3건(Glicerinas·Media Networks·Hirudin)은 **지금 규칙(081)으로도 ok** 로 나온다 — 이 규칙과 무관(넣을 때 본문이 달랐던 것으로 보임). 182 는 사람이 정한 값을 덮지 않으므로 그대로 둔다. ok 로 바꿀지는 대표 판단(`findings_scope_fix_2026-12-10.sql` 방식으로 행 지정 UPDATE).

### 3. 덮이지 않은 옛 행 21건 — 원인 분류

| 원인 | 건수 | 행 | 판정 |
|---|---|---|---|
| 서명 뒤 **각주**(EUA 철회 설명·Federal Register 인용, 503A 대량원료 정책 각주) — 위반 아님 | 15 | COVID 온라인 약국 9(pharmacygeoff·Dream Pharmacy·wellerectile·sandra-pharma·Pharmacy2Home·rx2go·buy-pharma·Extrapharmacy·Ivermectin24h) · GLP-1 판매 6(ASN-LABS·GLP-1 Solution·GenLabMeds·MedClub·EA WORKS·Amazing Meds) | 새 추출기가 맞게 뺐다(누락 아님). 옛 행은 지적이 아닌 각주 — 공개 유지/반려는 대표 판단 |
| **인용문 속 "Conclusion:"** 을 서한 맺음말로 오인해 그 뒤 본문 전체 절단 | 1 | Iotech(`finding-b34a0b79…`, 18,668자 중 2,708자 이후 손실) | **추출 누락 — 수리**(`_WL_FOOTER_MARKERS_RE`: 콜론 붙은 Conclusion 제외). 같은 패턴 3서한 |
| BIMO "Examples of this failure include …: 1. Subject …" 하위 항목이 조항·위반 문형이 없어 품질 게이트에서 탈락 | 3 | Tarquinio 2 · Hoppers 1 | **추출 누락 — 수리**(위반 예시 목록 머리 뒤 연속 번호 항목은 게이트 통과). 같은 머리 5서한 |
| 대조 오탐 — 따옴표 모양만 다름("…" ↔ “…”) | 1 | Regenerative Processing Plant(`finding-5fba9580…`) | 내용 동일 = 화면 중복. `stale_covered` 가 따옴표를 같게 본다 |
| 대조 오탐 — 옛 덩어리 문장 앞에 절 제목("Misbranded Drug Violations ") | 1 | Dermal Source(`finding-924ffb92…`) | 내용 동일 = 화면 중복. `stale_covered` 가 앞 절 제목을 떼고 본다 |

저장 단계에서 자르는 것은 없다(푸터 표식 수리는 오히려 잘리던 본문을 살린다).

### 적용 순서 (비서실 → 대표 승인)

1. 이 PR 머지 — 새로 들어오는 서한과 매일 따라잡기(최근 14일 본문 교체분)에만 새 추출기가 쓰인다. 기존 행은 바뀌지 않는다.
2. **대표 승인 1** — migration 182 적용(한 트랜잭션). 기대 UPDATE 2(Amgen 반려 행).
3. **미리보기** — `GRM FDA 483 OCR Recovery` 수동 실행 `target=wl`, `wl_followup_changed_by=backfill_wl_%`, `apply=false`. 기대: Exela·Iotech 등 본문 교체 문서에서 `pending_insert` 가 새로 생기고(쪼개진 항목·살아난 항목), `supersede_uncovered` 가 21 → 18 근처(Regenerative·Dermal 이 덮임으로, BIMO 는 문서에 따라). 숫자를 보고 멈춘다.
4. **대표 승인 2** — 3 과 같은 입력으로 `apply=true`(새 행 삽입 → 자동 승격·번역). 번역이 끝난 뒤 다음 실행의 숨김(166)이 덮인 옛 덩어리(Exela 9a5daf 등)를 '대체됨'으로 돌린다.
5. 본문 교체 기록이 없는 나머지 같은 패턴 서한(번호 경계 ~47 중 대부분)은 위 경로로 다시 뽑히지 않는다 — 본문 변경 없이 추출기만 바뀐 문서를 다시 뽑는 도구는 별도 작업.
6. 각주 15행의 공개 유지/반려는 대표 판단(accepted 행이라 `findings_review_queue decide` 로는 못 바꾼다).

## 후속 2차 (2026-12-11) — 각주 15행 숨김 · 같은 패턴 서한 재추출 도구

### 3) 각주 15행 — `not_finding` (migration 183)
- 원문 재확인: 15행 모두 본문의 서명("Sincerely") **뒤**에서 시작하는 각주(EUA 안내 9 · 503A 조제 안내 6)이고, 위반 서술이 아니다. 15행 모두 accepted·`ok` 이며 각 서한에 공개 행이 1개 이상 더 남는다.
- accepted 행이라 검토 판정(decide)으로 못 바꾸므로, 가산 값 `scope_status='not_finding'` 으로 숨긴다. 기존 superseded·rejected 와 겹치지 않고, `findings_exclusions` 에 이전 값을 남겨 `grm_findings_unexclude` 로 되돌린다.
- 명단: `docs/findings_not_finding_2026-12-10.json` (finding_id + 기대 raw_signal_id + 근거).

### 4) 재추출 도구 — `wl_reextract.py`
- 대상 확정은 정규식이 아니라 **실제 추출 차이**로 한다: 각 WL 서한을 지금 추출기와 #2184 이전 추출기(수리 3건을 하나씩 되돌림)로 둘 다 돌려 결과가 다른 서한만 고르고, 원인(번호 경계·Conclusion:·위반 예시 목록)을 붙인다.
- 고른 서한은 `raw_body_followup.followup` 을 그대로 탄다(새 글만 넣기 → 번역·정리 후 `--supersede` 로 덮인 옛 행만 대체됨, 덮이지 않은 옛 행은 공개 유지·보고).
- 정확한 dry 수치는 전체 본문(약 22MB)을 읽어야 해서 로컬(서비스 키 없음)에서는 못 낸다. 머지 뒤 워크플로 미리보기로 낸다. SQL 근사 대상: 번호 경계 약 47통 + Conclusion: 3통 + 위반 예시 목록 5통.

### 적용 순서 (모두 대표 승인 뒤)
1. PR 머지.
2. migration 183 운영 적용 (값 추가·표·함수만, 기존 행 변화 0).
3. `GRM WL Findings Fix` mode=exclude apply=false → 15행 모두 `exclude` 인지 확인 → apply=true.
4. mode=reextract apply=false → 대상 서한 명단·`pending_insert`·`supersede_due`·`supersede_uncovered` 확인 → apply=true (새 행 넣기만).
5. 새 행 번역·정리 뒤 mode=reextract apply=true supersede=true (덮인 옛 행만 대체됨).
