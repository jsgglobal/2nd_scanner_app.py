import streamlit as st
import yfinance as yf
import pandas as pd
from datetime import datetime, timedelta
import concurrent.futures
import plotly.graph_objects as go
import time
import random

# --- 페이지 기본 설정 ---
st.set_page_config(page_title="정밀 종목 분석기", layout="wide")

# --- 메인 앱 시작 ---
st.title("🚀 개별 종목 정밀 타점 분석기 및 차트 대시보드")
st.markdown("입력된 종목을 병렬로 초고속 분석하고, 매매 타점이 표시된 차트와 함께 투자 의견을 확인하세요.")

# --- 2. 핵심 분석 로직 함수 (재시도 및 Rate Limit 방지 로직 추가) ---
def analyze_stock(ticker_symbol):
    # 서버 차단 방지를 위한 최대 3회 재시도(Retry) 로직 적용
    for attempt in range(3):
        try:
            # 동시에 많은 요청이 몰리지 않도록 미세한 랜덤 딜레이 부여
            time.sleep(random.uniform(0.2, 0.7))
            
            stock = yf.Ticker(ticker_symbol)
            info = stock.info
            
            if not info or ('shortName' not in info and 'longName' not in info):
                return {"ticker": ticker_symbol, "error": "장외주식(OTC), 상장폐지 또는 야후 미지원 종목입니다."}
            
            company_name = info.get('longName', info.get('shortName', ticker_symbol))
            
            hist = stock.history(period="2y")
            
            if hist.empty or len(hist) < 130:
                return {"ticker": ticker_symbol, "error": "차트 분석을 위한 상장 기간 데이터가 부족합니다."}

            latest = hist.iloc[-1]
            actual_current_price = round(latest['Close'], 2)

            op_margin = info.get('operatingMargins')
            op_margin = op_margin if op_margin is not None else 0
            
            fundamentals = {
                "name": company_name,
                "price": actual_current_price, 
                "per": info.get('trailingPE', 'N/A'),
                "pbr": info.get('priceToBook', 'N/A'),
                "debt_to_equity": info.get('debtToEquity', 'N/A'),
                "operating_margin": op_margin,
            }

            # --- 기술적 지표 계산 ---
            delta = hist['Close'].diff()
            gain = delta.where(delta > 0, 0.0)
            loss = -delta.where(delta < 0, 0.0)
            avg_gain = gain.ewm(alpha=1/14, adjust=False).mean()
            avg_loss = loss.ewm(alpha=1/14, adjust=False).mean()
            rs = avg_gain / avg_loss
            hist['RSI_14'] = 100 - (100 / (1 + rs))

            exp1 = hist['Close'].ewm(span=12, adjust=False).mean()
            exp2 = hist['Close'].ewm(span=26, adjust=False).mean()
            hist['MACD'] = exp1 - exp2
            hist['MACD_signal'] = hist['MACD'].ewm(span=9, adjust=False).mean()

            hist['MA20'] = hist['Close'].rolling(window=20).mean()
            hist['MA120'] = hist['Close'].rolling(window=120).mean()
            std20 = hist['Close'].rolling(window=20).std()
            hist['BB_lower'] = hist['MA20'] - (std20 * 2)
            
            # MFI 및 거래량 분석 추가
            if 'Volume' in hist.columns:
                hist['Vol_MA20'] = hist['Volume'].rolling(window=20).mean()
                latest_vol = hist['Volume'].iloc[-1]
                avg_vol = hist['Vol_MA20'].iloc[-1]
                vol_ratio = (latest_vol / avg_vol) if avg_vol and avg_vol > 0 else 1.0
                
                typical_price = (hist['High'] + hist['Low'] + hist['Close']) / 3
                raw_money_flow = typical_price * hist['Volume']
                delta_tp = typical_price.diff()
                
                positive_flow = raw_money_flow.where(delta_tp > 0, 0.0)
                negative_flow = raw_money_flow.where(delta_tp < 0, 0.0)
                
                pos_flow_14 = positive_flow.rolling(window=14).sum()
                neg_flow_14 = negative_flow.rolling(window=14).sum()
                
                mfi_14 = 100 - (100 / (1 + (pos_flow_14 / neg_flow_14.replace(0, 1))))
                latest_mfi = mfi_14.iloc[-1]
                if pd.isna(latest_mfi): latest_mfi = 50.0
            else:
                vol_ratio = 1.0
                latest_mfi = 50.0
            
            latest_tech = hist.iloc[-1]
            
            technicals = {
                "rsi_14": round(latest_tech['RSI_14'], 2),
                "macd": round(latest_tech['MACD'], 2),
                "macd_signal": round(latest_tech['MACD_signal'], 2),
                "ma20": round(latest_tech['MA20'], 2),
                "ma120": round(latest_tech['MA120'], 2),
                "bb_lower": round(latest_tech['BB_lower'], 2),
                "disparity_120": round(((actual_current_price - latest_tech['MA120']) / latest_tech['MA120']) * 100, 2),
                "mfi_14": round(latest_mfi, 2),
                "vol_ratio": round(vol_ratio, 2)
            }
            
            buy_point = round(technicals['bb_lower'], 2)
            target_price = round(technicals['ma20'], 2)
            stop_loss = round(buy_point * 0.95, 2)
            
            # 다이내믹 맞춤형 설명 조립
            mfi_desc = "강한 매수 자금(거래대금) 유입이 포착된 상태로," if latest_mfi > 60 else ("매도세가 소진되며 자금 이탈이 진정된 상태로," if latest_mfi < 40 else "자금 흐름이 중립적인 상태로,")
            
            vol_desc = f"최근 거래량이 20일 평균의 {vol_ratio:.1f}배 수준으로 "
            if vol_ratio >= 1.5:
                vol_desc += "의미 있는 거래대금이 동반되었습니다. "
            elif vol_ratio < 0.8:
                vol_desc += "투매 물량이 감소하며 바닥을 다지고 있습니다. "
            else:
                vol_desc += "일반적인 거래 수준을 유지하고 있습니다. "
                
            rsi_desc = f"RSI({technicals['rsi_14']}) 과매도" if technicals['rsi_14'] <= 35 else f"RSI({technicals['rsi_14']}) 기술적 지지"
            target_profit = ((target_price / actual_current_price) - 1) * 100 if actual_current_price > 0 else 0

            buy_reason = f"**[교차검증 근거]** 기존 볼린저밴드 하단선 단일 지표의 한계를 보완하기 위해 거래대금 보조지표(MFI)를 적용했습니다. {mfi_desc} {vol_desc}현재 {rsi_desc} 구간과 맞물려 통계적으로 반등 신뢰도가 높은 매수 포인트입니다."
            target_reason = f"**[목표 근거]** 1차 저항선인 20일 평균선(${target_price})을 목표로 합니다. 진입 시 약 {target_profit:.1f}%의 기대 수익을 추구하는 자리이며, 현재 MACD 추세({technicals['macd']})를 고려할 때 '평균 회귀' 성질에 의해 도달 확률이 높은 1차 익절 라인입니다."
            stop_reason = f"**[리스크 관리]** 매수 진입선(${buy_point}) 대비 -5% 이탈 가격입니다. 볼린저 하단을 실망 매물과 함께 강하게 하향 이탈할 경우 추세 하락의 시작일 수 있으므로 기계적 손절이 필수적인 마지노선입니다."
            
            trading_plan = {
                "buy_point": buy_point,
                "target_price": target_price,
                "stop_loss": stop_loss,
                "buy_reason": buy_reason,
                "target_reason": target_reason,
                "stop_reason": stop_reason
            }
            
            margin_status = "흑자" if fundamentals['operating_margin'] > 0 else "적자"
            debt_status = fundamentals['debt_to_equity']
            
            if technicals['rsi_14'] <= 35 and margin_status == "흑자":
                opinion_status = "🟢 매수 고려 (과매도+우량)"
            elif margin_status == "적자" or (debt_status != 'N/A' and debt_status > 200):
                opinion_status = "🔴 위험 (재무 불건전)"
            elif technicals['rsi_14'] > 35:
                opinion_status = "🟡 관망 (타점 대기)"
            else:
                opinion_status = "⚪ 기타"

            chart_df = hist.tail(120).copy()
            chart_data = {
                "Date": chart_df.index.strftime('%Y-%m-%d').tolist(), 
                "Close": chart_df['Close'].tolist()
            }

            return {
                "ticker": ticker_symbol,
                "error": None,
                "fundamentals": fundamentals, 
                "technicals": technicals, 
                "trading_plan": trading_plan,
                "opinion_status": opinion_status,
                "chart_data": chart_data 
            }
            
        except Exception as e:
            err_msg = str(e)
            # 야후 서버 통신 제한(Rate Limit) 또는 일시적인 파싱(NoneType) 에러 발생 시 재시도
            if "Too Many Requests" in err_msg or "Rate limited" in err_msg or "NoneType" in err_msg:
                if attempt < 2:
                    time.sleep(random.uniform(1.0, 3.0)) # 1~3초 대기 후 재시도
                    continue
            
            # 최종 실패 시 보기 흉한 영어 에러 대신 깔끔한 한글 메시지 반환
            return {"ticker": ticker_symbol, "error": "상장폐지, 합병, 또는 야후 서버 일시적 접속 제한 종목입니다."}

# --- 3. 데이터 입력 화면 ---
if 'analysis_results' not in st.session_state:
    st.session_state['analysis_results'] = []

if 'uploader_key' not in st.session_state:
    st.session_state['uploader_key'] = 0

col_input1, col_input2 = st.columns(2)

with col_input1:
    st.subheader("✍️ 개별 종목 입력")
    ticker_input = st.text_input(
        "분석할 종목 코드(Ticker) 입력 (여러개는 쉼표로 구분)", 
        max_chars=50,
        key=f"ticker_input_{st.session_state['uploader_key']}"
    ).upper()

with col_input2:
    st.subheader("📁 엑셀/CSV 일괄 업로드")
    uploaded_file = st.file_uploader(
        "종목 리스트 파일 업로드", 
        type=['csv', 'xlsx', 'xls'],
        key=f"file_uploader_{st.session_state['uploader_key']}"
    )

col_btn1, col_btn2 = st.columns(2)
with col_btn1:
    execute_btn = st.button("🚀 초고속 정밀 분석 실행", width="stretch")
with col_btn2:
    reset_btn = st.button("🔄 전체 초기화 (Reset)", width="stretch")

if reset_btn:
    st.session_state['analysis_results'] = []
    st.session_state['uploader_key'] += 1 
    st.rerun()

if execute_btn:
    tickers_to_search = []
    
    if ticker_input:
        tickers_to_search.extend([t.strip() for t in ticker_input.split(",") if t.strip()])
        
    if uploaded_file is not None:
        try:
            if uploaded_file.name.endswith('.csv'):
                df = pd.read_csv(uploaded_file)
            else:
                df = pd.read_excel(uploaded_file)
                
            ticker_col = next((col for col in df.columns if col.lower() in ['ticker', '종목코드']), None)
            if ticker_col:
                tickers_to_search.extend(df[ticker_col].dropna().astype(str).tolist())
            else:
                st.error("파일에 'Ticker' 또는 '종목코드' 열이 없습니다.")
        except Exception as e:
            st.error(f"파일을 읽는 중 오류가 발생했습니다: {e}")

    tickers_to_search = list(dict.fromkeys(tickers_to_search)) 

    if not tickers_to_search:
        st.warning("분석할 종목이 없습니다.")
    else:
        st.info(f"총 {len(tickers_to_search)}개 종목 분석 중... (안정적인 처리를 위해 잠시만 기다려주세요)")
        progress_bar = st.progress(0)
        results = []
        
        # [핵심 수정] Rate Limit 방지를 위해 동시 접속(worker) 개수를 10개에서 4개로 줄임
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            future_to_ticker = {executor.submit(analyze_stock, t): t for t in tickers_to_search}
            for i, future in enumerate(concurrent.futures.as_completed(future_to_ticker)):
                results.append(future.result())
                progress_bar.progress((i + 1) / len(tickers_to_search))
                
        st.success("분석 완료!")
        st.session_state['analysis_results'] = results

# --- 4. 분석 결과 출력 및 필터/다운로드 대시보드 ---
if st.session_state['analysis_results']:
    st.divider()
    st.header("📋 종합 분석 대시보드")
    
    valid_results = [res for res in st.session_state['analysis_results'] if res.get('error') is None]
    error_results = [res for res in st.session_state['analysis_results'] if res.get('error') is not None]
    
    filter_option = st.radio(
        "🔎 화면에 표시할 투자 의견 그룹을 선택하세요:",
        ["🔍 전체 보기", "🟢 매수 고려 (과매도+우량)", "🟡 관망 (타점 대기)", "🔴 위험 (재무 불건전)", "⚪ 기타"],
        horizontal=True
    )
    
    filtered_results = []
    for res in valid_results:
        if filter_option == "🔍 전체 보기":
            filtered_results.append(res)
        elif res['opinion_status'] == filter_option:
            filtered_results.append(res)
            
    priority_map = {
        "🟢 매수 고려 (과매도+우량)": 1,
        "🟡 관망 (타점 대기)": 2,
        "⚪ 기타": 3,
        "🔴 위험 (재무 불건전)": 4
    }
    
    filtered_results.sort(key=lambda x: (
        priority_map.get(x['opinion_status'], 5), 
        x['technicals']['rsi_14']
    ))
            
    if filtered_results:
        export_data = []
        for r in filtered_results:
            row_data = {
                "종목코드": r['ticker'],
                "종목명": r['fundamentals']['name'],
                "투자의견": r['opinion_status'],
                "현재가($)": r['fundamentals']['price']
            }
            row_data["매수가($)"] = r['trading_plan']['buy_point']
            row_data["목표가($)"] = r['trading_plan']['target_price']
            row_data["손절가($)"] = r['trading_plan']['stop_loss']
            row_data["RSI(14)"] = r['technicals']['rsi_14']
            row_data["MFI(자금흐름)"] = r['technicals']['mfi_14']
            row_data["이격도(%)"] = r['technicals']['disparity_120']
            
            export_data.append(row_data)
        
        df_export = pd.DataFrame(export_data)
        csv_data = df_export.to_csv(index=False).encode('utf-8-sig')
        
        st.download_button(
            label=f"📥 현재 화면에 보이는 종목({len(filtered_results)}개) 리스트 엑셀 다운로드",
            data=csv_data,
            file_name=f"분석결과_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv",
        )
    
    st.write(f"결과: 총 {len(valid_results)}종목 성공 / 화면 표시: {len(filtered_results)}종목 / 실패: {len(error_results)}종목")
    
    if error_results:
        with st.expander("⚠️ 데이터 로드 실패 종목 보기 (장외주식, 상장폐지 등)"):
            for err in error_results:
                st.error(f"{err['ticker']}: {err['error']}")

    st.divider()

    for result in filtered_results:
        fund = result["fundamentals"]
        tech = result["technicals"]
        plan = result["trading_plan"]
        t = result["ticker"]
        chart = result["chart_data"]
        
        with st.container():
            col_title, col_opinion = st.columns([3, 1])
            with col_title:
                st.markdown(f"### 🏷️ {t} ({fund['name']})")
            with col_opinion:
                st.markdown(f"#### {result['opinion_status']}")
            
            col1, col2, col3, col4 = st.columns(4)
            col1.metric("현재가", f"${fund['price']}")
            col2.metric("RSI (14일)", f"{tech['rsi_14']}")
            col3.metric("MFI (자금흐름)", f"{tech['mfi_14']}")
            
            margin_str = "흑자" if fund['operating_margin'] > 0 else "적자"
            col4.metric("영업이익/부채", f"{margin_str} / {fund['debt_to_equity']}")

            st.markdown("##### 📈 최근 6개월 주가 추이 및 매매 타점")
            fig = go.Figure()
            
            fig.add_trace(go.Scatter(
                x=chart['Date'], 
                y=chart['Close'], 
                mode='lines', 
                name='종가', 
                line=dict(color='#1f77b4', width=2)
            ))
            
            fig.add_hline(
                y=plan['target_price'], 
                line_dash="dash", 
                line_color="orange", 
                annotation_text=f"목표가 (${plan['target_price']})", 
                annotation_position="top left"
            )
            
            fig.add_hline(
                y=plan['buy_point'], 
                line_dash="dash", 
                line_color="green", 
                annotation_text=f"매수가 (${plan['buy_point']})", 
                annotation_position="bottom left"
            )
            
            fig.add_hline(
                y=plan['stop_loss'], 
                line_dash="dash", 
                line_color="red", 
                annotation_text=f"손절가 (${plan['stop_loss']})", 
                annotation_position="bottom left"
            )
            
            fig.update_layout(
                height=250, 
                margin=dict(l=10, r=10, t=20, b=10), 
                xaxis_title="", 
                yaxis_title="가격 ($)", 
                showlegend=False,
                yaxis=dict(autorange=True, fixedrange=False), 
                xaxis=dict(autorange=True, fixedrange=False)
            )
            
            st.plotly_chart(fig, width="stretch")

            with st.expander("🎯 매매 전략 및 상세 타점 보기 (클릭하여 펼치기)", expanded=False):
                c1, c2, c3 = st.columns(3)
                with c1:
                    st.success(f"**🟢 매수가: ${plan['buy_point']}**\n\n{plan['buy_reason']}")
                with c2:
                    st.warning(f"**🟡 목표가: ${plan['target_price']}**\n\n{plan['target_reason']}")
                with c3:
                    st.error(f"**🔴 손절가: ${plan['stop_loss']}**\n\n{plan['stop_reason']}")

        st.markdown("---")
