<script setup>
import {
  ApiOutlined,
  ApartmentOutlined,
  AppstoreOutlined,
  CodeOutlined,
  ControlFilled,
  ControlOutlined,
  ExceptionOutlined,
    FileTextOutlined,
  FunctionOutlined,
  HomeOutlined,
  InfoCircleOutlined,
  LinkOutlined,
  LoginOutlined,
  MenuOutlined,
  MessageOutlined,
  QrcodeOutlined,
  RadarChartOutlined,
  RadiusSettingOutlined,
  RobotOutlined,
  SettingOutlined,
  SwitcherOutlined,
  SwapOutlined,
  ToolOutlined,
  WifiOutlined,
} from '@vicons/antd';
import { FileUpload, MapMarkedAlt, Server, Tasks } from "@vicons/fa";
import {
  darkTheme,
  dateZhCN,
  lightTheme,
  NButton,
  NConfigProvider,
  NDialogProvider,
  NDrawer,
  NDrawerContent,
  NGlobalStyle,
  NIcon,
  NMenu,
  NMessageProvider,
  NNotificationProvider,
  zhCN
} from 'naive-ui';
import { computed, h, onMounted, onUnmounted, provide, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import GossipNotifToast from './components/GossipNotifToast.vue';
import NativeMessageBridge from './components/NativeMessageBridge.vue';
import ShellPanel from './components/ShellPanel.vue';
import AiFab from './components/AiFab.vue';
import AgvControlModal from './components/AgvControlModal.vue';
import ProjectSetupWizard from './components/ProjectSetupWizard.vue';
import { currentProjectName, openSetupWizard } from './composables/projectSetup';
import { loadProjectStatus } from './composables/projectStatus';
import { useBackendVersion } from './composables/backendVersion';
import { applyBodyBg } from './composables/bg';
import { useAccentColor } from './composables/theme';
import { sendPagePath } from './composables/gossipNotif';
import { ribbon } from './composables/ribbon';
import { useScrollCat } from './composables/scrollCat';
import { useShellStore } from './composables/useShellStore';

const shellStore = useShellStore();
shellStore.checkEnabled().then(() => {
  if (shellStore.enabled.value) shellStore.restore();
});

const { showScrollCat } = useScrollCat();

// 快速终端抽屉 ref
const shellPanelRef = ref(null);

// Ctrl+` 切换快速终端
function onGlobalKeydown(e) {
  if (e.ctrlKey && e.key === '`') {
    e.preventDefault();
    shellPanelRef.value?.toggle();
  }
}
onMounted(() => document.addEventListener('keydown', onGlobalKeydown));
onUnmounted(() => document.removeEventListener('keydown', onGlobalKeydown));
const buildTime = __BUILD_TIME__ || "null";
const REPO = 'https://github.com/2412322029/agvmon';
const { versionInfo, loadBackendVersion } = useBackendVersion();
const backendVersion = computed(() => versionInfo.value.version || '');
const backendGitHash = computed(() => versionInfo.value.git_hash || '');
loadBackendVersion().catch(() => {});
const router = useRouter();
const route = useRoute();
// 服务器选择页是独立布局：不显示导航、页脚和全局浮层
const isServerPage = computed(() => route.path === '/servers');
// 必须早于下方带 immediate 的路由 watcher 声明，否则回调里访问会触发 TDZ
const mobileMenuOpen = ref(false);
const clicktimes = ref(Number(localStorage.getItem('clicktimes')) || 3);
const darkMode = ref(localStorage.getItem('dark_mode') === 'true');

function scrollToTop(e) {
  e?.preventDefault?.();
  const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
}

onMounted(() => {
  applyBodyBg();
  document.documentElement.dataset.theme = darkMode.value ? 'dark' : 'light';
  applyThemeColor(darkMode.value);
  if (clicktimes.value > 0) {
    ribbon(clicktimes.value);
  }

  const backToTop = document.querySelector('.back-to-top');
  const handleScroll = () => {
    const scroHei = window.scrollY || document.documentElement.scrollTop;
    if (scroHei > 500) {
      backToTop.style.top = '-200px';
    } else {
      backToTop.style.top = '-999px';
    }
  };
  window.addEventListener('scroll', handleScroll);
  backToTop.addEventListener('click', scrollToTop);

  onUnmounted(() => {
    window.removeEventListener('scroll', handleScroll);
    backToTop.removeEventListener('click', scrollToTop);
  });
});

function applyThemeColor(isDark) {
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) meta.setAttribute('content', isDark ? '#18181c' : '#ffffff')
}

watch(darkMode, (newVal) => {
  document.documentElement.dataset.theme = newVal ? 'dark' : 'light';
  applyThemeColor(newVal)
});

watch(route, (newRoute) => {
  const title = newRoute.meta.disc || 'AGV监控系统';
  document.title = title;
  mobileMenuOpen.value = false;
  sendPagePath(newRoute.path);
}, { immediate: true });

provide('darkMode', darkMode);

const theme = computed(() => darkMode.value ? darkTheme : lightTheme);

const { accentColor, themeOverrides, loadFromServer } = useAccentColor()
loadFromServer()

// Helper function to render icons
const renderIcon = (icon) => {
  return () => h(NIcon, null, { default: () => h(icon) });
};

// Menu structure for desktop with submenus and icons
const menuOptions = computed(() => [
  {
    label: '首页',
    key: '/',
    icon: renderIcon(HomeOutlined),
    onClick: () => router.push('/')
  },
  {
    label: 'AI 助手',
    key: '/assistant',
    icon: renderIcon(RobotOutlined),
    onClick: () => router.push('/assistant')
  },
  {
    label: '管理',
    key: 'system',
    icon: renderIcon(ApiOutlined),
    children: [
      {
        label: '服务管理',
        key: '/service',
        icon: renderIcon(Server),
        onClick: () => router.push('/service')
      },
      {
        label: 'SSH 连接',
        key: '/ssh',
        icon: renderIcon(LinkOutlined),
        onClick: () => router.push('/ssh')
      },
      {
        label: 'SSH 连接管理',
        key: '/ssh-mgr',
        icon: renderIcon(RadiusSettingOutlined),
        onClick: () => router.push('/ssh-mgr')
      },
      {
        label: 'TCP 客户端',
        key: '/tcp-client',
        icon: renderIcon(SwapOutlined),
        onClick: () => router.push('/tcp-client')
      },
      {
        label: 'AGV 控制',
        key: '/agv-control',
        icon: renderIcon(ControlOutlined),
        onClick: () => router.push('/agv-control')
      },
      {
        label: '用户脚本',
        key: '/user-script',
        icon: renderIcon(FunctionOutlined),
        onClick: () => router.push('/user-script')
      },
      {
        label: 'Lua 帮助',
        key: '/lua-help',
        icon: renderIcon(FileTextOutlined),
        onClick: () => router.push('/lua-help')
      }
    ]
  },
  {
    label: '工具',
    key: 'tools',
    icon: renderIcon(ToolOutlined),
    children: [
      {
        label: '异常记录',
        key: '/exception-records',
        icon: renderIcon(ExceptionOutlined),
        onClick: () => router.push('/exception-records')
      },
      {
        label: '日志分析',
        key: '/log-parser',
        icon: renderIcon(FileTextOutlined),
        onClick: () => router.push('/log-parser')
      },
      {
        label: '激光轮廓',
        key: '/laser-outline',
        icon: renderIcon(RadarChartOutlined),
        onClick: () => router.push('/laser-outline')
      },
      {
        label: 'AGV-EQ协议解析',
        key: '/agv-eq-protocol-parser',
        icon: renderIcon(SwitcherOutlined),
        onClick: () => router.push('/agv-eq-protocol-parser')
      },
      {
        label: '电梯报文工具',
        key: '/lift-protocol',
        icon: renderIcon(ApartmentOutlined),
        onClick: () => router.push('/lift-protocol')
      },
      {
        label: '文件上传管理',
        key: '/file-upload',
        icon: renderIcon(FileUpload),
        onClick: () => router.push('/file-upload')
      },
      {
        label: '聊天室',
        key: '/chat',
        icon: renderIcon(MessageOutlined),
        onClick: () => router.push('/chat')
      },
      {
        label: 'DM编解码',
        key: '/dmdtx-decode',
        icon: renderIcon(QrcodeOutlined),
        onClick: () => router.push('/dmdtx-decode')
      },
                  ...(shellStore.enabled.value ? [{
        label: 'Web Shell',
        key: '/shell',
        icon: renderIcon(CodeOutlined),
        onClick: () => { router.push('/shell'); }
      }] : []),
      {
        label: '局域网',
        key: '/gossip',
        icon: renderIcon(WifiOutlined),
        onClick: () => router.push('/gossip')
      }
    ]
  },
  {
    label: '外部服务',
    key: 'external',
    icon: renderIcon(LinkOutlined),
    children: [
      {
        label: 'RCS Web 登录',
        key: '/rcs-web-login',
        icon: renderIcon(LoginOutlined),
        onClick: () => router.push('/rcs-web-login')
      },
      {
        label: '任务查询',
        key: '/task-query',
        icon: renderIcon(Tasks),
        onClick: () => router.push('/task-query')
      },
      {
        label: '任务派发',
        key: '/task-dispatch',
        icon: renderIcon(Tasks),
        onClick: () => router.push('/task-dispatch')
      },
      {
        label: '拓扑地图',
        key: '/map',
        icon: renderIcon(MapMarkedAlt),
        onClick: () => router.push('/map')
      },
      {
        label: '地图监控',
        key: '/topology',
        icon: renderIcon(ApartmentOutlined),
        onClick: () => router.push('/topology')
      },
      {
        label: '3D 地图',
        key: '/topology-3d',
        icon: renderIcon(RadarChartOutlined),
        onClick: () => router.push('/topology-3d')
      },
      {
        label: 'WCS设备状态',
        key: '/wcs-status',
        icon: renderIcon(ControlFilled),
        onClick: () => router.push('/wcs-status')
      }
    ]
  },
  {
    label: '项目配置',
    key: '/projects',
    icon: renderIcon(AppstoreOutlined),
    onClick: () => router.push('/projects')
  },
  {
    label: "设置",
    key: "/setting",
    icon: renderIcon(SettingOutlined),
    onClick: () => router.push('/setting')
  },
  {
    label: "关于",
    key: "/about",
    icon: renderIcon(InfoCircleOutlined),
    onClick: () => router.push('/about')
  }
]);

// Mobile menu: keep groups as collapsible submenus so long lists don't flood
// the drawer; clicking a group header expands/collapses its children.
const mobileMenuOptions = computed(() =>
  menuOptions.value.map((item) => {
    if (item.children) {
      return {
        label: item.label,
        key: item.key,
        icon: item.icon,
        children: item.children.map((child) => ({
          label: child.label,
          key: child.key,
          icon: child.icon,
        })),
      }
    }
    return { label: item.label, key: item.key, icon: item.icon };
  })
);

// 打开抽屉时自动展开当前页面所在的分组，其余分组保持折叠
const mobileExpandedKeys = ref([]);
watch(
  () => route.path,
  (path) => {
    const group = menuOptions.value.find((item) =>
      item.children?.some((child) => child.key === path)
    );
    mobileExpandedKeys.value = group ? [group.key] : [];
  },
  { immediate: true }
);
const handleMobileExpandedKeys = (keys) => {
  mobileExpandedKeys.value = keys;
};

// 处理移动端菜单选择
const handleMobileMenuSelect = (key) => {
  if (key.startsWith('/')) {
    mobileMenuOpen.value = false;
    if (key !== route.path) router.push(key);
  }
};
// 处理菜单选择事件
const handleUpdateValue = (key) => {
  if (key.startsWith('/')) {
    router.push(key);
  }
};
// 检测是否为移动端
const isMobile = ref(false);

// 当前路由路径，用于高亮当前页面
const currentRoute = computed(() => route.path);

// 更新窗口大小检测函数
const updateIsMobile = () => {
  isMobile.value = window.innerWidth < 992;
};

// 组件挂载时初始化
onMounted(() => {
  updateIsMobile();
  window.addEventListener('resize', updateIsMobile);
});

// 读取当前项目；首次启用项目级配置且尚未初始化时自动打开引导
onMounted(async () => {
  try {
    const data = await loadProjectStatus();
    // 非白名单来源只能看项目名，不能改配置，别把引导弹窗硬塞给它们
    if (data.needs_setup && data.can_manage) openSetupWizard();
  } catch {
    /* 项目接口不可用时按普通模式运行 */
  }
});

// 组件卸载时移除事件监听器
onUnmounted(() => {
  window.removeEventListener('resize', updateIsMobile);
});
</script>

<template>

  <n-config-provider :locale="zhCN" :date-locale="dateZhCN" :theme="theme" :theme-overrides="themeOverrides">
    <n-notification-provider>
    <n-message-provider>
      <NativeMessageBridge>
      <n-dialog-provider>
        <GossipNotifToast />
        <!-- 顶部导航 -->
        <div class="top-nav" v-show="!isServerPage">
          <!-- 桌面端显示完整菜单 -->
          <div v-if="!isMobile" class="desktop-menu">
            <NMenu mode="horizontal" :options="menuOptions" :value="currentRoute" @update:value="handleUpdateValue"
              style="height: 60px; line-height: 60px;align-items: center;" responsive :indent="18" />
            <span
              v-if="currentProjectName && route.path !== '/projects'"
              class="project-pill"
              :title="`当前项目：${currentProjectName}`"
            >
              <span class="project-pill-dot" />
              {{ currentProjectName }}
            </span>
          </div>
          <!-- 移动端显示当前页面 + 抽屉菜单 -->
          <div v-else class="mobile-menu">
            <div class="mobile-menu-title">
              <span class="mobile-title">{{ route.meta.disc || 'AGVmon' }}</span>
              <span
                v-if="currentProjectName && route.path !== '/projects'"
                class="project-pill mobile"
              >{{ currentProjectName }}</span>
            </div>
            <NButton
              quaternary
              circle
              class="mobile-menu-btn"
              aria-label="打开菜单"
              @click="mobileMenuOpen = true"
            >
              <NIcon :component="MenuOutlined" :size="22" />
            </NButton>
          </div>
        </div>

        <NDrawer
          v-model:show="mobileMenuOpen"
          placement="right"
          width="min(320px, 86vw)"
          :trap-focus="true"
        >
          <NDrawerContent closable>
            <template #header>
              <div class="mobile-drawer-head">
                <span class="mobile-drawer-title">AGVmon</span>
                <span class="mobile-drawer-sub">{{ route.meta.disc || '' }}<template v-if="currentProjectName"> · {{ currentProjectName }}</template></span>
              </div>
            </template>
            <NMenu
              mode="vertical"
              :value="currentRoute"
              :options="mobileMenuOptions"
              :indent="16"
              :expanded-keys="mobileExpandedKeys"
              accordion
              @update:expanded-keys="handleMobileExpandedKeys"
              @update:value="handleMobileMenuSelect"
            />
          </NDrawerContent>
        </NDrawer>

        <!-- 主要内容区域 -->
        <main id="main-content" :class="{ 'is-server-page': isServerPage }">
          <router-view />
          <div v-show="showScrollCat" class="back-to-top cd-top faa-float animated cd-is-visible" style="top: -900px;"></div>
          <footer
            v-show="!isServerPage"
            class="app-footer"
            :class="{ 'footer-hidden-chat': route.path === '/chat' || route.path === '/assistant' || route.path === '/topology-3d' || route.path === '/laser-outline' || route.path === '/map' }"
            :style="{ '--accent': accentColor || '#18a058' }"
          >
            <div class="footer-inner">
              <div class="footer-brand">
                <span class="footer-mark"><NIcon :component="RobotOutlined" /></span>
                <span class="footer-name">AGVmon</span>
                <span class="footer-sep">·</span>
                <span>© 2026 Lolik</span>
                <span
                  v-if="backendVersion"
                  class="footer-ver"
                  :title="'build: ' + buildTime + (backendGitHash ? ' · ' + backendGitHash : '')"
                >v{{ backendVersion }}</span>
              </div>
              <div class="footer-links">
                <a :href="REPO" target="_blank" rel="noopener">GitHub</a>
                <span>·</span>
                <a href="/docs" target="_blank" rel="noopener">Swagger</a>
                <span>·</span>
                <a href="/redoc" target="_blank" rel="noopener">ReDoc</a>
                <span>·</span>
                <a href="#" @click.prevent="scrollToTop">回到顶部 ↑</a>
              </div>
            </div>
          </footer>
          <canvas id="cbg" class="rib"
            style="opacity: 0.6; position: fixed; top: 0px; left: 0px; z-index: -2; width: 100%; height: 70%; pointer-events: none;">
          </canvas>
        </main>

        <!-- 全局终端 / 引导 / AI 浮层（服务器选择页隐藏） -->
        <div v-show="!isServerPage">
          <ShellPanel ref="shellPanelRef" v-if="shellStore.enabled.value" />
          <ProjectSetupWizard />
          <AiFab />
        </div>
        <!-- AGV 控制弹窗（首页侧边栏/详情栏打开；点击空白不关闭，需主动关闭） -->
        <AgvControlModal />
      </n-dialog-provider>
      </NativeMessageBridge>
    </n-message-provider>
    </n-notification-provider>
    <n-global-style />
  </n-config-provider>
</template>

<style scoped>
/* 全局样式 */
a {
  color: #1890ff;
  text-decoration: none;
  transition: color 0.2s ease;
}
#main-content {
  padding: 3px;
  max-width: 1400px;
  margin: 0 auto;
}

#main-content.is-server-page {
  margin-top: 0;
  max-width: none;
}

/* ── 全站页脚 ── */
.app-footer {
  margin-top: 40px;
  font-size: 11.5px;
  color: rgb(118, 124, 130);
  /* 与关于页一致的柔光，保证页脚在动态丝带上也清晰 */
  text-shadow: 0 1px 2px #fff, 0 0 12px #fff, 0 0 24px #fff;
}

[data-theme="dark"] .app-footer {
  color: rgba(255, 255, 255, 0.52);
  text-shadow: 0 1px 2px #18181c, 0 0 12px #18181c, 0 0 24px #18181c;
}

/* 聊天室保持全屏，仅隐藏页脚，不参与路由容器重排 */
.app-footer.footer-hidden-chat {
  display: none;
}

.footer-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  max-width: 960px;
  margin: 0 auto;
  padding: 20px 16px calc(6px + env(safe-area-inset-bottom));
  border-top: 1px solid #ebebf0;
}

[data-theme="dark"] .footer-inner {
  border-top-color: rgba(255, 255, 255, 0.12);
}

.footer-brand {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  font-weight: 600;
  color: rgb(51, 54, 57);
}

[data-theme="dark"] .footer-brand {
  color: rgba(255, 255, 255, 0.82);
}

.footer-mark {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  font-size: 11px;
  color: #fff;
  background: var(--accent, #18a058);
}

.footer-name {
  font-weight: 650;
}

.footer-sep {
  color: #d9d9d9;
}

[data-theme="dark"] .footer-sep {
  color: rgba(255, 255, 255, 0.18);
}

.footer-ver {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 10px;
  font-weight: 400;
  color: rgb(150, 155, 160);
}

[data-theme="dark"] .footer-ver {
  color: rgba(255, 255, 255, 0.42);
}

.footer-links {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px;
}

.footer-links span {
  color: #d9d9d9;
}

[data-theme="dark"] .footer-links span {
  color: rgba(255, 255, 255, 0.18);
}

.footer-links a {
  color: inherit;
  text-decoration: none;
  transition: color 0.16s ease;
}

.footer-links a:hover {
  color: var(--accent, #18a058);
}

@media (max-width: 640px) {
  .footer-inner {
    align-items: flex-start;
    flex-direction: column;
    gap: 9px;
    padding: 18px 12px calc(6px + env(safe-area-inset-bottom));
  }
}

@media (max-width: 992px) {
  #main-content {
    margin-top: calc(30px + env(safe-area-inset-top));
  }
}

@media (min-width: 992px) {
  #main-content {
    margin-top: 60px;
  }
}

.top-nav {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 1000;
  padding-left: env(safe-area-inset-left);
  padding-right: env(safe-area-inset-right);
  backdrop-filter: blur(20px) saturate(1.3);
}

@media (max-width: 992px) {
  .top-nav {
    padding-top: env(safe-area-inset-top);
  }
}

[data-theme="dark"] .top-nav {
  border-bottom: 1px solid #656565;
  background-color: rgba(20, 20, 20, 0.6);
}

[data-theme="light"] .top-nav {
  border-bottom: 1px solid #292929;
  background-color: rgba(255, 255, 255, 0.6);
}

:deep(.n-menu) {
  background-color: transparent;
  border-bottom: none;
  transition: all 0.3s ease;
}

:deep(.n-menu-item) {
  font-size: 16px;
  font-weight: 500;
  transition: all 0.2s ease;
  border-radius: 6px;
  margin: 0 4px;
}

:deep(.n-menu-item:hover) {
  background-color: rgba(0, 0, 0, 0.05);
}

:deep(.n-submenu .n-submenu-arrow) {
  transition: transform 0.2s ease;
}

/* Active/current route styling */
/* :deep(.n-menu-item--selected) {
  background-color: rgba(0, 100, 255, 0.1) !important;
  color: #1890ff;
  font-weight: 600;
} */

/* 移动端菜单触控区域 */
@media (max-width: 992px) {
  :deep(.n-menu-item-content) {
    min-height: 44px;
    display: flex;
    align-items: center;
  }

  :deep(.n-menu-item) {
    font-size: 15px;
  }
}

/* 移动端菜单样式 */
.mobile-menu {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 40px;
  padding: 0 6px 0 14px;
  transition: all 0.3s ease;
}

.mobile-menu-title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.project-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  max-width: 190px;
  margin-right: 12px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
  color: #18a058;
  background: rgba(24, 160, 88, 0.1);
  border: 1px solid rgba(24, 160, 88, 0.22);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.project-pill.mobile {
  margin-right: 0;
  padding: 2px 8px;
  max-width: 120px;
  font-size: 11px;
}

.project-pill-dot {
  width: 6px;
  height: 6px;
  flex-shrink: 0;
  border-radius: 50%;
  background: #18a058;
}

[data-theme="dark"] .project-pill {
  color: #4fd08a;
  background: rgba(24, 160, 88, 0.16);
  border-color: rgba(24, 160, 88, 0.3);
}

[data-theme="dark"] .project-pill-dot {
  background: #4fd08a;
}

.mobile-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 15px;
  font-weight: 600;
  color: rgb(51, 54, 57);
}

[data-theme="dark"] .mobile-title {
  color: rgba(255, 255, 255, 0.86);
}

.mobile-menu-btn {
  width: 40px;
  height: 40px;
  flex-shrink: 0;
}

.mobile-drawer-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mobile-drawer-title {
  font-size: 16px;
  font-weight: 600;
}

.mobile-drawer-sub {
  font-size: 12px;
  color: var(--n-text-color-3, #888);
}

:deep(.n-menu-item-group-title) {
  font-size: 12px;
  font-weight: 600;
  opacity: 0.6;
  padding-top: 8px;
}

.desktop-menu {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
}

.desktop-menu :deep(.n-menu) {
  flex: 1;
  min-width: 0;
}

/* Smooth transitions for menu interactions */
:deep(.n-menu-item-content .n-base-icon),
:deep(.n-menu-item .n-icon) {
  transition: all 0.2s ease;
}

/* Adjust submenu styling */
:deep(.n-submenu .n-submenu-trigger) {
  border-radius: 6px;
}
</style>

<style>
html {
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.36) transparent;
}
html[data-theme='dark'] {
  scrollbar-color: rgba(203, 213, 225, 0.24) transparent;
}
* {
  scrollbar-width: thin;
  scrollbar-color: rgba(100, 116, 139, 0.32) transparent;
}
html[data-theme='dark'] * {
  scrollbar-color: rgba(203, 213, 225, 0.22) transparent;
}
*::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}
*::-webkit-scrollbar-track {
  background: transparent;
}
*::-webkit-scrollbar-thumb {
  background: rgba(100, 116, 139, 0.32);
  border-radius: 999px;
  border: 2px solid transparent;
  background-clip: content-box;
}
*::-webkit-scrollbar-thumb:hover {
  background: rgba(100, 116, 139, 0.55);
  background-clip: content-box;
}
*::-webkit-scrollbar-corner {
  background: transparent;
}
html[data-theme='dark'] *::-webkit-scrollbar-thumb {
  background: rgba(203, 213, 225, 0.24);
  background-clip: content-box;
}
html[data-theme='dark'] *::-webkit-scrollbar-thumb:hover {
  background: rgba(203, 213, 225, 0.42);
  background-clip: content-box;
}
</style>
