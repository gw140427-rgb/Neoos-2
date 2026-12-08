import { useMemo, useRef, useState } from 'react';

type EventItem = {
  year: string;
  title: string;
  text: string;
};

type Country = {
  id: string;
  name: string;
  period: string;
  landmark: string;
  subtitle: string;
  fact: string;
  events: EventItem[];
};

const countries: Country[] = [
  {
    id: 'korea',
    name: '한국',
    period: '조선',
    landmark: '경복궁',
    subtitle: '한양 · 궁궐 도시',
    fact: '한양은 조선시대 약 500년 동안 수도 역할을 했어요.',
    events: [
      { year: '1392', title: '조선 건국', text: '이성계가 조선을 세우며 새로운 왕조가 시작됐어요.' },
      { year: '1394', title: '한양 천도', text: '조선의 수도가 한양으로 옮겨졌어요.' },
      { year: '1395', title: '경복궁 창건', text: '조선의 법궁인 경복궁이 세워지기 시작했어요.' },
      { year: '1443', title: '훈민정음 창제', text: '세종대왕이 백성이 쉽게 글을 읽고 쓰도록 훈민정음을 만들었어요.' },
    ],
  },
  {
    id: 'egypt',
    name: '이집트',
    period: '고대 이집트',
    landmark: '기자의 대피라미드',
    subtitle: '나일강 · 피라미드 지대',
    fact: '나일강은 고대 이집트의 농업과 도시 생활에 큰 영향을 주었어요.',
    events: [
      { year: '기원전 3100', title: '왕국 통일', text: '상·하 이집트가 통일되며 고대 이집트 문명이 크게 발전했어요.' },
      { year: '기원전 2560', title: '대피라미드', text: '쿠푸 왕의 피라미드가 기자에 세워졌어요.' },
      { year: '기원전 1500', title: '신왕국 번영', text: '신왕국 시대에 이집트의 영토와 문화가 크게 성장했어요.' },
      { year: '기원전 30', title: '프톨레마이오스 왕조 종료', text: '클레오파트라 7세 시대 이후 이집트는 로마의 지배를 받게 됐어요.' },
    ],
  },
  {
    id: 'rome',
    name: '로마',
    period: '로마 제국',
    landmark: '콜로세움',
    subtitle: '포룸 · 제국의 도시',
    fact: '로마의 도로와 수도교는 넓은 제국을 연결하는 데 중요한 역할을 했어요.',
    events: [
      { year: '기원전 753', title: '로마 건국 전승', text: '전승에 따르면 로물루스가 로마를 세웠다고 전해져요.' },
      { year: '기원전 27', title: '제정 시작', text: '옥타비아누스가 아우구스투스가 되며 로마 제정이 시작됐어요.' },
      { year: '80', title: '콜로세움 개장', text: '플라비우스 원형경기장이 완공되어 대규모 행사가 열렸어요.' },
      { year: '476', title: '서로마 제국 쇠퇴', text: '서로마 제국의 황제권이 무너지며 고대 로마 시대가 막을 내렸어요.' },
    ],
  },
  {
    id: 'china',
    name: '중국',
    period: '명나라',
    landmark: '자금성',
    subtitle: '베이징 · 황궁 도시',
    fact: '자금성은 명·청 시대 황제가 거주하고 국가 행사를 치르던 궁궐이에요.',
    events: [
      { year: '1368', title: '명나라 건국', text: '주원장이 명나라를 세우고 새로운 왕조를 시작했어요.' },
      { year: '1406', title: '자금성 건설 시작', text: '베이징에서 거대한 황궁 건설이 시작됐어요.' },
      { year: '1420', title: '자금성 완공', text: '황궁이 완성되어 베이징의 중심 궁궐이 되었어요.' },
      { year: '1405', title: '정화의 원정', text: '정화가 대규모 함대를 이끌고 여러 지역을 항해했어요.' },
    ],
  },
  {
    id: 'japan',
    name: '일본',
    period: '에도 시대',
    landmark: '에도성',
    subtitle: '에도 · 성곽 도시',
    fact: '에도 시대에는 에도를 중심으로 상업과 도시 문화가 크게 발달했어요.',
    events: [
      { year: '1603', title: '에도 막부 시작', text: '도쿠가와 이에야스가 쇼군이 되며 에도 막부가 시작됐어요.' },
      { year: '1600', title: '세키가하라 전투', text: '도쿠가와 세력이 승리하며 일본의 정치 질서가 크게 바뀌었어요.' },
      { year: '1700', title: '에도 도시 성장', text: '에도가 인구가 많은 거대한 도시로 성장했어요.' },
      { year: '1868', title: '메이지 유신', text: '막부 체제가 끝나고 새로운 정치 체제가 시작됐어요.' },
    ],
  },
  {
    id: 'india',
    name: '인도',
    period: '무굴 제국',
    landmark: '타지마할',
    subtitle: '아그라 · 무굴 건축',
    fact: '타지마할은 무굴 제국 시대에 만들어진 대표적인 대리석 건축물이에요.',
    events: [
      { year: '1526', title: '무굴 제국 시작', text: '바부르가 북인도에 무굴 제국을 세웠어요.' },
      { year: '1632', title: '타지마할 건설', text: '샤 자한이 아그라에서 타지마할 건설을 시작했어요.' },
      { year: '1653', title: '타지마할 완성', text: '수십 년에 걸친 공사 끝에 거대한 묘당이 완성됐어요.' },
      { year: '1757', title: '플라시 전투', text: '전투 이후 영국 동인도 회사의 벵골 지역 영향력이 커졌어요.' },
    ],
  },
  {
    id: 'greece',
    name: '그리스',
    period: '고대 그리스',
    landmark: '파르테논 신전',
    subtitle: '아테네 · 아크로폴리스',
    fact: '아테네의 아크로폴리스는 고대 그리스 건축과 문화를 보여주는 대표적인 유적이에요.',
    events: [
      { year: '기원전 508', title: '아테네 민주정 발전', text: '아테네에서 시민이 정치에 참여하는 민주정이 발전했어요.' },
      { year: '기원전 490', title: '마라톤 전투', text: '그리스 도시국가들과 페르시아 사이의 전쟁에서 중요한 전투가 벌어졌어요.' },
      { year: '기원전 447', title: '파르테논 건설', text: '아테네 아크로폴리스에 파르테논 신전 건설이 시작됐어요.' },
      { year: '기원전 323', title: '헬레니즘 시대', text: '알렉산드로스 대왕의 정복 이후 그리스 문화가 넓은 지역으로 퍼졌어요.' },
    ],
  },
  {
    id: 'france',
    name: '프랑스',
    period: '절대왕정',
    landmark: '베르사유 궁전',
    subtitle: '베르사유 · 왕궁 도시',
    fact: '베르사유 궁전은 프랑스 왕권의 상징으로 발전한 거대한 궁전이에요.',
    events: [
      { year: '1643', title: '루이 14세 즉위', text: '루이 14세가 왕위에 올라 프랑스 절대왕정의 전성기를 이끌었어요.' },
      { year: '1682', title: '베르사유 궁전 확대', text: '왕실과 정부의 중심이 베르사유로 옮겨졌어요.' },
      { year: '1789', title: '프랑스 혁명', text: '프랑스에서 큰 사회·정치적 변화가 시작됐어요.' },
      { year: '1804', title: '나폴레옹 황제 즉위', text: '나폴레옹이 황제가 되며 프랑스의 정치 질서가 다시 바뀌었어요.' },
    ],
  },
  {
    id: 'uk',
    name: '영국',
    period: '산업혁명',
    landmark: '런던 타워',
    subtitle: '런던 · 산업 도시',
    fact: '영국은 18~19세기 산업혁명이 빠르게 진행되며 근대 산업사회 형성에 큰 영향을 주었어요.',
    events: [
      { year: '1215', title: '마그나 카르타', text: '왕권을 제한하고 법의 원칙을 강조한 문서가 만들어졌어요.' },
      { year: '1688', title: '명예혁명', text: '영국의 의회 중심 정치 발전에 중요한 전환점이 되었어요.' },
      { year: '1760', title: '산업혁명 확산', text: '방직과 증기기관 등을 중심으로 산업화가 빠르게 진행됐어요.' },
      { year: '1851', title: '만국박람회', text: '런던에서 대규모 산업·과학 박람회가 열렸어요.' },
    ],
  },
  {
    id: 'usa',
    name: '미국',
    period: '독립과 산업화',
    landmark: '독립기념관',
    subtitle: '필라델피아 · 신생 국가',
    fact: '미국의 독립과 헌법 제정은 근대 정치사의 중요한 사건으로 평가돼요.',
    events: [
      { year: '1776', title: '독립선언', text: '13개 식민지가 독립을 선언했어요.' },
      { year: '1787', title: '헌법 제정', text: '미국 헌법이 제정되어 새로운 연방 정부의 틀이 마련됐어요.' },
      { year: '1861', title: '남북전쟁 시작', text: '미국에서 연방과 남부 연합 사이의 전쟁이 시작됐어요.' },
      { year: '1969', title: '달 착륙', text: '아폴로 11호가 달에 착륙하며 우주 탐사의 새로운 장을 열었어요.' },
    ],
  },
  {
    id: 'korea',
    name: '한국',
    period: '조선',
    landmark: '경복궁',
    subtitle: '한양 · 궁궐 도시',
    fact: '한양은 조선시대 약 500년 동안 수도 역할을 했어요.',
    events: [
      { year: '1392', title: '조선 건국', text: '이성계가 조선을 세우며 새로운 왕조가 시작됐어요.' },
      { year: '1394', title: '한양 천도', text: '조선의 수도가 한양으로 옮겨졌어요.' },
      { year: '1395', title: '경복궁 창건', text: '조선의 법궁인 경복궁이 세워지기 시작했어요.' },
      { year: '1443', title: '훈민정음 창제', text: '세종대왕이 백성이 쉽게 글을 읽고 쓰도록 훈민정음을 만들었어요.' },
    ],
  },
  {
    id: 'egypt',
    name: '이집트',
    period: '고대 이집트',
    landmark: '기자의 대피라미드',
    subtitle: '나일강 · 피라미드 지대',
    fact: '나일강은 고대 이집트의 농업과 도시 생활에 큰 영향을 주었어요.',
    events: [
      { year: '기원전 3100', title: '왕국 통일', text: '상·하 이집트가 통일되며 고대 이집트 문명이 크게 발전했어요.' },
      { year: '기원전 2560', title: '대피라미드', text: '쿠푸 왕의 피라미드가 기자에 세워졌어요.' },
      { year: '기원전 1500', title: '신왕국 번영', text: '신왕국 시대에 이집트의 영토와 문화가 크게 성장했어요.' },
      { year: '기원전 30', title: '프톨레마이오스 왕조 종료', text: '클레오파트라 7세 시대 이후 이집트는 로마의 지배를 받게 됐어요.' },
    ],
  },
  {
    id: 'rome',
    name: '로마',
    period: '로마 제국',
    landmark: '콜로세움',
    subtitle: '포룸 · 제국의 도시',
    fact: '로마의 도로와 수도교는 넓은 제국을 연결하는 데 중요한 역할을 했어요.',
    events: [
      { year: '기원전 753', title: '로마 건국 전승', text: '전승에 따르면 로물루스가 로마를 세웠다고 전해져요.' },
      { year: '기원전 27', title: '제정 시작', text: '옥타비아누스가 아우구스투스가 되며 로마 제정이 시작됐어요.' },
      { year: '80', title: '콜로세움 개장', text: '플라비우스 원형경기장이 완공되어 대규모 행사가 열렸어요.' },
      { year: '476', title: '서로마 제국 쇠퇴', text: '서로마 제국의 황제권이 무너지며 고대 로마 시대가 막을 내렸어요.' },
    ],
  },
  {
    id: 'china',
    name: '중국',
    period: '명나라',
    landmark: '자금성',
    subtitle: '베이징 · 황궁 도시',
    fact: '자금성은 명·청 시대 황제가 거주하고 국가 행사를 치르던 궁궐이에요.',
    events: [
      { year: '1368', title: '명나라 건국', text: '주원장이 명나라를 세우고 새로운 왕조를 시작했어요.' },
      { year: '1406', title: '자금성 건설 시작', text: '베이징에서 거대한 황궁 건설이 시작됐어요.' },
      { year: '1420', title: '자금성 완공', text: '황궁이 완성되어 베이징의 중심 궁궐이 되었어요.' },
      { year: '1405', title: '정화의 원정', text: '정화가 대규모 함대를 이끌고 여러 지역을 항해했어요.' },
    ],
  },
  {
    id: 'japan',
    name: '일본',
    period: '에도 시대',
    landmark: '에도성',
    subtitle: '에도 · 성곽 도시',
    fact: '에도 시대에는 에도를 중심으로 상업과 도시 문화가 크게 발달했어요.',
    events: [
      { year: '1603', title: '에도 막부 시작', text: '도쿠가와 이에야스가 쇼군이 되며 에도 막부가 시작됐어요.' },
      { year: '1600', title: '세키가하라 전투', text: '도쿠가와 세력이 승리하며 일본의 정치 질서가 크게 바뀌었어요.' },
      { year: '1700', title: '에도 도시 성장', text: '에도가 인구가 많은 거대한 도시로 성장했어요.' },
      { year: '1868', title: '메이지 유신', text: '막부 체제가 끝나고 새로운 정치 체제가 시작됐어요.' },
    ],
  },
];

function App() {
  const [country, setCountry] = useState(countries[0]);
  const [selected, setSelected] = useState(countries[0].events[2]);
  const [angle, setAngle] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [showInfo, setShowInfo] = useState(true);
  const dragStartX = useRef<number | null>(null);

  const selectCountry = (next: Country) => {
    setCountry(next);
    setSelected(next.events[Math.min(2, next.events.length - 1)]);
    setAngle(0);
    setZoom(1);
  };

  const yearLabel = useMemo(() => selected.year, [selected]);
  const rotate = (amount: number) => setAngle(value => value + amount);

  return (
    <main className="app">
      <header className="topbar">
        <div>
          <div className="eyebrow">HISTORY 3D · WORLD</div>
          <h1>역사 3D 탐험</h1>
        </div>
        <button
          className="infoButton"
          onClick={() => setShowInfo(value => !value)}
          aria-label={showInfo ? '역사 설명 닫기' : '역사 설명 열기'}
        >
          {showInfo ? '×' : 'i'}
        </button>
      </header>

      <section className="countryPicker" aria-label="역사 나라 선택">
        {countries.map(item => (
          <button
            key={item.id}
            className={country.id === item.id ? 'country active' : 'country'}
            onClick={() => selectCountry(item)}
          >
            <span>{item.name}</span>
            <small>{item.period}</small>
          </button>
        ))}
      </section>

      <section className="hero">
        <div className="sceneWrap">
          <div
            className={`scene scene-${country.id}`}
            onPointerDown={event => {
              dragStartX.current = event.clientX;
              event.currentTarget.setPointerCapture(event.pointerId);
            }}
            onPointerMove={event => {
              if (dragStartX.current === null) return;
              const delta = event.clientX - dragStartX.current;
              if (Math.abs(delta) >= 4) {
                rotate(delta * 0.45);
                dragStartX.current = event.clientX;
              }
            }}
            onPointerUp={event => {
              dragStartX.current = null;
              event.currentTarget.releasePointerCapture(event.pointerId);
            }}
            onPointerCancel={() => {
              dragStartX.current = null;
            }}
            style={{
              transform: `scale(${zoom}) rotateX(58deg) rotateZ(${angle}deg)`,
            }}
          >
            <div className="ground" />
            <div className="mountain mountainA" />
            <div className="mountain mountainB" />
            <div className="road roadA" />
            <div className="road roadB" />
            <div className="palaceWall wallFront" />
            <div className="palaceWall wallBack" />
            <div className="palaceWall wallLeft" />
            <div className="palaceWall wallRight" />
            <div className="landmarkMain">
              <div className="landmarkRoof" />
              <div className="landmarkBody">{country.landmark}</div>
            </div>
            <div className="landmarkSmall">
              <div className="smallRoof" />
            </div>
            <div className="tree tree1" />
            <div className="tree tree2" />
            <div className="tree tree3" />
            <div className="tree tree4" />
            <div className="marker">
              <div className="markerPulse" />
              <span>{selected.year}</span>
            </div>
          </div>

          <div className="sceneLabel">
            <span>{country.name} · {country.period}</span>
            <strong>{country.subtitle}</strong>
          </div>

          <div className="controls">
            <button onClick={() => rotate(-12)} aria-label="왼쪽으로 회전">↶</button>
            <button onClick={() => setZoom(value => Math.min(1.3, value + 0.1))} aria-label="확대">＋</button>
            <button onClick={() => setZoom(value => Math.max(0.8, value - 0.1))} aria-label="축소">−</button>
            <button onClick={() => rotate(12)} aria-label="오른쪽으로 회전">↷</button>
          </div>
        </div>

        {showInfo && (
          <aside className="infoCard">
            <div className="cardTag">{yearLabel} · {country.name} 역사 포인트</div>
            <h2>{selected.title}</h2>
            <p>{selected.text}</p>
            <div className="fact">💡 {country.fact}</div>
          </aside>
        )}
      </section>

      <section className="timeline">
        <div className="sectionHead">
          <div>
            <span className="eyebrow">TIME TRAVEL</span>
            <h2>{country.name}의 시간을 움직여 봐</h2>
          </div>
          <span className="count">{country.events.length}개 사건</span>
        </div>

        <div className="eventRail">
          {country.events.map(item => (
            <button
              key={item.year}
              className={selected.year === item.year ? 'event active' : 'event'}
              onClick={() => setSelected(item)}
            >
              <span className="dot" />
              <strong>{item.year}</strong>
              <span>{item.title}</span>
            </button>
          ))}
        </div>
      </section>

      <section className="next">
        <div>
          <span className="eyebrow">WORLD MAP</span>
          <h2>다른 나라를 탐험해 봐</h2>
        </div>
        <div className="worldHint">
          <span>현재 탐험 중</span>
          <strong>{country.name} · {country.period}</strong>
        </div>
      </section>
    </main>
  );
}

export default App;
