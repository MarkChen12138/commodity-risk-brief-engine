# Yahoo Finance Hadoop Streaming Commands

This repo keeps the public `yfinance` ingestion plus Hadoop Streaming profiling/cleaning flow as a standalone module.

## Generate Raw Extracts

```bash
python - <<'PY'
from risk_brief_engine.data_sources.yfinance import export_data
export_data(output_dir="data/raw/yfinance")
PY
```

## Upload Raw Files To HDFS

```bash
hdfs dfs -mkdir -p /user/$USER/commodity-risk-brief/yfinance/raw
hdfs dfs -put -f data/raw/yfinance/yfinance_equity.csv /user/$USER/commodity-risk-brief/yfinance/raw/
hdfs dfs -put -f data/raw/yfinance/yfinance_rates.csv /user/$USER/commodity-risk-brief/yfinance/raw/
hdfs dfs -put -f data/raw/yfinance/yfinance_vix.csv /user/$USER/commodity-risk-brief/yfinance/raw/
```

## Run Profiling Job

```bash
hadoop jar /usr/lib/hadoop-mapreduce/hadoop-streaming.jar \
  -D mapreduce.job.name="yf_profile_equity" \
  -input /user/$USER/commodity-risk-brief/yfinance/raw/yfinance_equity.csv \
  -output /user/$USER/commodity-risk-brief/yfinance/profile_equity \
  -files mapreduce/yfinance_profile_mapper.py,mapreduce/yfinance_profile_reducer.py \
  -mapper "python3 yfinance_profile_mapper.py" \
  -reducer "python3 yfinance_profile_reducer.py"
```

Inspect the output:

```bash
hdfs dfs -cat /user/$USER/commodity-risk-brief/yfinance/profile_equity/part-* | head -n 20
```

## Run Cleaning Job

```bash
hadoop jar /usr/lib/hadoop-mapreduce/hadoop-streaming.jar \
  -D mapreduce.job.name="yf_clean_equity" \
  -input /user/$USER/commodity-risk-brief/yfinance/raw/yfinance_equity.csv \
  -output /user/$USER/commodity-risk-brief/yfinance/clean_equity \
  -files mapreduce/yfinance_clean_mapper.py,mapreduce/yfinance_clean_reducer.py \
  -mapper "python3 yfinance_clean_mapper.py" \
  -reducer "python3 yfinance_clean_reducer.py"
```

Pull a merged sample back locally:

```bash
hdfs dfs -getmerge /user/$USER/commodity-risk-brief/yfinance/clean_equity cleaned_yfinance_equity.csv
```

