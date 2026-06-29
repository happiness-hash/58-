# 58同城租房采集与通勤筛选工具

这是一个公开展示版项目，用于演示如何采集 58 同城租房信息，并结合高德 Web 服务计算到目标地点的步行/公交通勤时间。项目支持两种模式：

- 列表页分页抓取
- 基于高德 POI 种子词搜索抓取

## 项目特点

- 支持人工登录/验证码处理
- 支持 58 详情页结构化字段提取
- 支持高德地理编码、步行通勤、公交通勤计算
- 支持流式写入 Excel，方便长时间运行
- 所有关键参数通过环境变量配置，方便改城市、改预算、改目标地点

## 合规说明

本项目仅用于学习、个人研究和数据整理。使用前请确认你的使用方式符合目标网站服务条款、当地法律法规和数据合规要求。公开仓库不会包含任何真实 API Key、Cookie、登录态、导出结果或浏览器 profile。

## 目录结构

```text
sale_58_rental_scraper/
  README.md
  requirements.txt
  .env.example
  run_list_demo.ps1
  run_poi_demo.ps1
  main_stream_by_list.py
  main_stream_by_poi.py
  wuba_rental/
    __init__.py
    config.py
    utils.py
    amap.py
    excel_writer.py
    scraper.py
```

## 环境准备

1. 安装 Python 3.10+
2. 安装依赖

```powershell
pip install -r requirements.txt
playwright install chromium
```

3. 复制配置模板并填写

```powershell
Copy-Item .env.example .env.local
```

## 关键配置

常用环境变量：

- `AMAP_API_KEY`：高德 Web 服务 Key
- `SCRAPE_CITY_NAME`：城市名，例如 `乌鲁木齐`
- `SCRAPE_CITY_CODE`：高德城市 code，例如 `650100`
- `SCRAPE_58_START_URL`：58 租房入口，例如 `https://xj.58.com/chuzu/`
- `TARGET_PLACE`：目标地点，例如 `乌鲁木齐新市区高新人才大厦`
- `MAX_RENT`：最大月租
- `MAX_COMMUTE_MINUTES`：最大通勤分钟数
- `TARGET_RENTAL_COUNT`：希望筛出的目标数量

## 运行方式

### 1. 列表页分页抓取

```powershell
python main_stream_by_list.py
```

或直接使用示例脚本：

```powershell
.\run_list_demo.ps1
```

### 2. 基于高德 POI 搜索抓取

```powershell
python main_stream_by_poi.py
```

或直接使用示例脚本：

```powershell
.\run_poi_demo.ps1
```

## 输出说明

默认会生成：

- `output/58_stream_output.xlsx`
- `output/58_poi_output.xlsx`

工作表说明：

- `全部抓取`：所有抓到并完成高德补充的房源
- `符合条件`：按照距离、通勤、租金筛选后的结果
- `高德POI种子`：仅 POI 模式下输出的搜索种子

## 适配建议

如果你要给不同客户使用，通常只需要改这些值：

- `SCRAPE_CITY_NAME`
- `SCRAPE_CITY_CODE`
- `SCRAPE_58_START_URL`
- `TARGET_PLACE`
- `MAX_RENT`
- `MAX_COMMUTE_MINUTES`

## 注意事项

- 58 同城有风控，建议开启人工登录模式
- 运行过程中如果浏览器弹出登录或验证，不要关闭窗口
- 高德接口有频率限制，建议保留请求间隔
- 由于页面结构可能变化，后续可能需要微调选择器
