import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';

const stations = ['청계', '시청', '중앙', '한강', '강남', '신도시'];
const stationDistances = [18, 41, 64, 87, 110, 133];

function box(
  parent: THREE.Object3D,
  size: [number, number, number],
  position: [number, number, number],
  material: THREE.Material
) {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size), material);
  mesh.position.set(...position);
  parent.add(mesh);
  return mesh;
}

function App() {
  const mountRef = useRef<HTMLDivElement>(null);
  const worldRef = useRef<THREE.Group | null>(null);
  const runningRef = useRef(true);
  const doorsRef = useRef(false);
  const cameraModeRef = useRef<'cab' | 'external'>('cab');
  const speedRef = useRef(18);
  const targetSpeedRef = useRef(18);
  const [speed, setSpeed] = useState(18);
  const [running, setRunning] = useState(true);
  const [station, setStation] = useState(0);
  const [mapOpen, setMapOpen] = useState(true);
  const [cameraMode, setCameraMode] = useState<'cab' | 'external'>('cab');
  const [doorsOpen, setDoorsOpen] = useState(false);
  const [signal, setSignal] = useState('진행');
  const [distance, setDistance] = useState(0);
  const worldZRef = useRef(0);
  const stationRef = useRef(0);

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x05070a);
    scene.fog = new THREE.Fog(0x05070a, 22, 120);

    const camera = new THREE.PerspectiveCamera(
      68,
      Math.max(1, mount.clientWidth) / Math.max(1, mount.clientHeight),
      0.1,
      180
    );

    const renderer = new THREE.WebGLRenderer({
      antialias: false,
      powerPreference: 'high-performance'
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.25));
    renderer.setSize(mount.clientWidth, mount.clientHeight);
    mount.appendChild(renderer.domElement);

    scene.add(new THREE.HemisphereLight(0x9db5d0, 0x16110e, 1.4));
    const cabLight = new THREE.PointLight(0xffe4bf, 2.8, 30);
    cabLight.position.set(0, 2.6, 1);
    scene.add(cabLight);

    const world = new THREE.Group();
    worldRef.current = world;
    scene.add(world);

    const wall = new THREE.MeshLambertMaterial({ color: 0x242a31 });
    const floor = new THREE.MeshLambertMaterial({ color: 0x101419 });
    const rail = new THREE.MeshLambertMaterial({ color: 0x9aa1a8 });
    const sleeper = new THREE.MeshLambertMaterial({ color: 0x564940 });
    const lamp = new THREE.MeshBasicMaterial({ color: 0xffdba5 });
    const platformMat = new THREE.MeshLambertMaterial({ color: 0x343b43 });
    const edgeMat = new THREE.MeshLambertMaterial({ color: 0xa52b42 });

    box(world, [16, 0.35, 150], [0, -0.25, -65], floor);
    box(world, [0.3, 6, 150], [-7.9, 2.6, -65], wall);
    box(world, [0.3, 6, 150], [7.9, 2.6, -65], wall);
    box(world, [16, 0.3, 150], [0, 6, -65], wall);

    for (let z = -3; z >= -145; z -= 4) {
      box(world, [0.15, 0.2, 3.6], [-1.35, 0.02, z], rail);
      box(world, [0.15, 0.2, 3.6], [1.35, 0.02, z], rail);
      box(world, [6.5, 0.14, 0.3], [0, -0.02, z], sleeper);
    }

    for (let z = -8; z >= -140; z -= 12) {
      box(world, [4.8, 0.16, 0.7], [0, 4.92, z], floor);
      box(world, [1.2, 0.08, 0.25], [0, 4.72, z], lamp);
    }

    for (let i = 0; i < stations.length; i++) {
      const z = -18 - i * 23;
      box(world, [4.2, 0.5, 11], [-4.8, 0.45, z], platformMat);
      box(world, [0.12, 1.1, 9.5], [-2.72, 0.95, z], edgeMat);
      box(
        world,
        [2.5, 1.8, 0.12],
        [-4.5, 2.2, z - 4.3],
        new THREE.MeshBasicMaterial({ color: 0xe7e9ec })
      );
    }

    // External-view train. It stays outside the cab camera, so it never blocks the driver's view.
    const train = new THREE.Group();
    train.position.set(0, 0, 0);
    const trainBody = new THREE.Mesh(
      new THREE.BoxGeometry(3.2, 2.7, 9),
      new THREE.MeshLambertMaterial({ color: 0x4b5563 })
    );
    trainBody.position.y = 1.5;
    train.add(trainBody);
    const trainRoof = new THREE.Mesh(
      new THREE.BoxGeometry(3.35, 0.25, 8.7),
      new THREE.MeshLambertMaterial({ color: 0x252b33 })
    );
    trainRoof.position.y = 3;
    train.add(trainRoof);
    const trainWindow = new THREE.Mesh(
      new THREE.BoxGeometry(2.7, 0.85, 0.12),
      new THREE.MeshBasicMaterial({ color: 0x9bb7c9 })
    );
    trainWindow.position.set(0, 2.15, -4.53);
    train.add(trainWindow);
    scene.add(train);

    // Cab dashboard.
    box(
      scene,
      [4.8, 0.45, 1.1],
      [0, 0.35, 7.0],
      new THREE.MeshLambertMaterial({ color: 0x20252b })
    );
    box(
      scene,
      [4.2, 0.18, 0.25],
      [0, 1.05, 7.05],
      new THREE.MeshBasicMaterial({ color: 0x9d1e35 })
    );

    let last = performance.now();
    let displayTick = 0;
    let frame = 0;

    const animate = (now: number) => {
      frame = requestAnimationFrame(animate);
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;

      const active = runningRef.current && !doorsRef.current;
      const desired = active ? targetSpeedRef.current : 0;
      const accel = 14 * dt;

      if (speedRef.current < desired) {
        speedRef.current = Math.min(desired, speedRef.current + accel);
      } else if (speedRef.current > desired) {
        speedRef.current = Math.max(desired, speedRef.current - accel);
      }

      if (active && speedRef.current > 0) {
        worldZRef.current = Math.min(
          133,
          worldZRef.current + speedRef.current * dt * 0.32
        );
        world.position.z = worldZRef.current;

        const nearest = stationDistances.reduce(
          (best, value, index) =>
            Math.abs(value - worldZRef.current) <
            Math.abs(stationDistances[best] - worldZRef.current)
              ? index
              : best,
          0
        );

        if (
          Math.abs(stationDistances[nearest] - worldZRef.current) < 9 &&
          nearest !== stationRef.current
        ) {
          stationRef.current = nearest;
          setStation(nearest);
        }

        if (
          Math.abs(stationDistances[nearest] - worldZRef.current) < 2 &&
          speedRef.current < 8
        ) {
          setSignal('정차 준비');
        } else if (speedRef.current >= 55) {
          setSignal('주의');
        } else {
          setSignal('진행');
        }

        if (worldZRef.current >= 133) {
          worldZRef.current = 133;
          world.position.z = 133;
          runningRef.current = false;
          targetSpeedRef.current = 0;
          setRunning(false);
          setSignal('종점');
        }
      }

      displayTick += dt;
      if (displayTick > 0.25) {
        displayTick = 0;
        setSpeed(Math.round(speedRef.current));
        setDistance(Math.round(worldZRef.current));
      }

      if (cameraModeRef.current === 'external') {
        camera.position.set(6.4, 4.4, 10.5);
        camera.lookAt(0, 1.2, 0);
      } else {
        camera.position.set(0, 2.15, 7.5);
        camera.rotation.set(-0.025, 0, 0);
      }

      renderer.render(scene, camera);
    };

    const resize = () => {
      const width = Math.max(1, mount.clientWidth);
      const height = Math.max(1, mount.clientHeight);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height, false);
    };

    window.addEventListener('resize', resize);
    resize();
    frame = requestAnimationFrame(animate);

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('resize', resize);
      renderer.dispose();
      scene.traverse(object => {
        if (object instanceof THREE.Mesh) {
          object.geometry.dispose();
          const materials = Array.isArray(object.material)
            ? object.material
            : [object.material];
          materials.forEach(material => material.dispose());
        }
      });
      worldRef.current = null;
      if (renderer.domElement.parentNode === mount) {
        mount.removeChild(renderer.domElement);
      }
    };
  }, []);

  useEffect(() => {
    runningRef.current = running;
  }, [running]);

  useEffect(() => {
    doorsRef.current = doorsOpen;
  }, [doorsOpen]);

  useEffect(() => {
    cameraModeRef.current = cameraMode;
  }, [cameraMode]);

  const toggleRunning = () => {
    if (worldZRef.current >= 133) {
      worldZRef.current = 0;
      if (worldRef.current) worldRef.current.position.z = 0;
      stationRef.current = 0;
      setStation(0);
      setDistance(0);
      setSignal('진행');
    }
    setRunning(value => !value);
  };

  const selectStation = (index: number) => {
    const target = stationDistances[index];
    worldZRef.current = target;
    stationRef.current = index;
    if (worldRef.current) {
      worldRef.current.position.z = target;
    }
    setStation(index);
    setDistance(target);
    setSignal(index === stations.length - 1 ? '종점' : '정차');
    setRunning(false);
    runningRef.current = false;
  };

  const adjustSpeed = (amount: number) => {
    const next = Math.max(0, Math.min(70, targetSpeedRef.current + amount));
    targetSpeedRef.current = next;
    if (next > 0 && worldZRef.current < 133) {
      setSignal('진행');
    }
  };

  const resetTrain = () => {
    worldZRef.current = 0;
    stationRef.current = 0;
    targetSpeedRef.current = 0;
    speedRef.current = 0;
    runningRef.current = false;
    doorsRef.current = false;
    if (worldRef.current) worldRef.current.position.z = 0;
    setSpeed(0);
    setStation(0);
    setRunning(false);
    setDoorsOpen(false);
    setSignal('정차');
    setDistance(0);
  };

  const toggleDoors = () => {
    if (speedRef.current < 2) {
      setDoorsOpen(value => !value);
      setSignal(doorsOpen ? '정차' : '문 열림');
    }
  };

  return (
    <main className="app">
      <header className="topbar">
        <div>
          <div className="eyebrow">METROSIM 3D</div>
          <h1>수도권 가상 1호선</h1>
        </div>
        <button className={running ? 'live' : ''} onClick={toggleRunning}>
          {running ? '● 운행 중' : 'Ⅱ 정지'}
        </button>
      </header>

      <section className="simulator">
        <div ref={mountRef} className="scene" aria-label="3D 지하철 운전 화면" />
        <div className="hud">
          <div><span>열차</span><strong>MS-101</strong></div>
          <div><span>속도</span><strong>{speed} km/h</strong></div>
          <div><span>상태</span><strong>{running ? '운행' : '정차'}</strong></div>
        </div>
        <div className="stationBadge">{stations[station]}역 · {signal}</div>
        <div className="extraHud">
          <span>거리 {distance} m</span>
          <span>{doorsOpen ? '문 열림' : '문 닫힘'}</span>
        </div>

        {mapOpen && (
          <div className="routeMap" aria-label="지하철 노선도">
            <div className="routeTitle">
              <strong>1호선 노선도</strong>
              <button onClick={() => setMapOpen(false)}>×</button>
            </div>
            <div className="routeLine">
              {stations.map((name, index) => (
                <button
                  key={name}
                  className={
                    station === index
                      ? 'mapStation current'
                      : station > index
                        ? 'mapStation passed'
                        : 'mapStation'
                  }
                  onClick={() => selectStation(index)}
                >
                  <i />
                  <span>{name}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {!mapOpen && (
          <button className="mapOpen" onClick={() => setMapOpen(true)}>
            🗺 노선도
          </button>
        )}

        <div className="controls">
          <button onClick={() => adjustSpeed(-5)}>− 감속</button>
          <button onClick={toggleRunning}>{running ? 'Ⅱ 정지' : '▶ 출발'}</button>
          <button onClick={() => adjustSpeed(5)}>＋ 가속</button>
          <button onClick={toggleDoors} disabled={speed > 2}>🚪 문</button>
          <button onClick={() => setCameraMode(value => value === 'cab' ? 'external' : 'cab')}>
            🎥 {cameraMode === 'cab' ? '외부' : '운전실'}
          </button>
          <button onClick={resetTrain}>↺ 리셋</button>
        </div>
      </section>

      <section className="panel">
        <div className="panelHead">
          <div>
            <span>현재 운행 구간</span>
            <h2>{stations[station]} → {stations[Math.min(stations.length - 1, station + 1)]}</h2>
          </div>
          <b>{cameraMode === 'cab' ? '3D CAB VIEW' : '3D EXTERNAL VIEW'}</b>
        </div>
        <div className="statusRow">
          <span>신호 <b>{signal}</b></span>
          <span>거리 <b>{distance}m</b></span>
          <span>문 <b>{doorsOpen ? '열림' : '닫힘'}</b></span>
        </div>
        <div className="stations">
          {stations.map((name, index) => (
            <button
              key={name}
              onClick={() => selectStation(index)}
              className={station === index ? 'chip active' : 'chip'}
            >
              {name}
            </button>
          ))}
        </div>
      </section>

      <footer>
        <span>● 3D 정상 운행</span>
        <span>저사양 모바일 최적화</span>
        <span>터치 조작 지원</span>
      </footer>
    </main>
  );
}

export default App;
