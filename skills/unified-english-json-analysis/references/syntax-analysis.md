# 長文構文解説の記述要領と例

## 一文ごとの分析

1. 主節の主語と定形動詞を特定する。必要に応じて S・V・O・C を示し、長い名詞句では中心語を挙げる。並列された節があれば接続位置を示す。倒置・挿入・強調・形式主語がある文では、通常の語順や対応する形も示す。
2. 従属節・関係節・分詞句・不定詞句・前置詞句を、実際の語句を引用してたどる。説明に必要な境界と係り先を示し、入れ子の場合は内側の主語・動詞や関係詞の節内での働きまで説明する。目的・理由・付帯状況など機能の判断は語順と文脈で根拠づける。
3. 解釈に関わる省略は補った形で示し、代名詞・指示語は本文中の具体的な語句や出来事に結び付ける。分詞や不定詞は意味上の主語を、受動は行為を受ける側を確認する。時制・相・助動詞・否定・比較が意味を変える場合は、どこに作用するかを明らかにする。
4. 最後に、構造から得られる訳し方、前後の文との関係、または誤読しやすい箇所の見分け方を述べる。複数の読みが成り立つ場合は、文脈に合う読みとその根拠を示す。会話文では、発話者の意図や質問と応答のつながりが構文の解釈に関わる場合に補足する。

標準的な長文の解説では、骨格・係り受け・文意を順に説明する数文を目安とし、構造が複雑なら必要なところまで展開する。説明に出る用語は、実際にどの語句に当てはまるかを明示する。選んだ引用文が完成本文に完全一致し、節・句の範囲、先行詞、省略の復元、訳の読みが一貫することを検証する。分析は既存の `grammar_analysis[].explanation_jp` の文字列に収める。

## 例1　長い主語と関係節、完了受動

> Most of the paths that residents once used to reach the river have been closed to protect nesting birds.

解説例  
主節の主語は Most of the paths that residents once used to reach the river、中心は複数の paths。that は paths を受ける目的格関係代名詞で、節内の residents が used の主語、used の目的語が関係詞に対応する。to reach the river は住民が道を利用した目的で、ここでの used to reach を過去の習慣の used to と読むと used の目的語に当たる that を説明できない。主節の定形動詞 have been closed は完了受動で、現在も道が閉鎖されている結果に焦点がある。文末の to protect は閉鎖の目的を述べ、川に行くという住民側の目的と区別する。

## 例2　内容節と関係詞節の違い、比較の省略

> The researchers found that children who read the illustrated guide recalled more details than those who read the plain version did.

解説例  
主節は The researchers [S]＋found [V]＋that 以下 [O]。that 節内は children ... [S]＋recalled [V]＋more details [O] で完結し、この that は発見の内容を導く。who read the illustrated guide では who が read の主語となって children の範囲を限定する。than 以下の those は children の代用で、who read the plain version が比較対象をもう一方の群に限定する。末尾の did は recalled details に相当し、比較するのは読んだ量ではなく、思い出した細部の数である。

## 例3　会話の指示と発話意図

前文で相手が列を避けられる経路を提案した場面を想定する。

> That way you won’t have to wait, and you might still catch your train.

解説例  
文頭の That way は相手が提案した経路を受け、その方法を取った場合の結果を導く副詞句。前半の won’t have to wait は「待つ必要がなくなる」と必要性を否定しており、待つことを禁止する意味にはならない。後半では and が結果を並列し、might が間に合う可能性、still が間に合う余地が残ることを示す。二つの結果の確実さが異なるため、前半は待たずに済む見通し、後半は乗車に間に合う可能性として訳す。
