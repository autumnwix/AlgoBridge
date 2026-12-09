*This doc is using for MVP.*  
for now, only


**Versions**
|version|date|status|description|
|--|--|--|--|
|v4|/|planned|/|
|v3|/|working on|/|
|v2|2026-12-06|active|/|
|v1|26-11-18|deprecated|initial MVP prototype|

---


#### how to run in virtual env 
**powershell**

```py
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --port 8000
```





**Answer**

B The total value of packed items  
Given info, goal, limit, choice rule  
2, [2,3,4], [3,4,5], 7  
max, v  
w, <=  
BC  
miss the best answer  
DP, 1+2  
max v  
dp[i-1][c], i-1, c-w, max  
1,1,1  
7, 9  
O(nW)  
A  
