"""Names of mods that only do something on a player's computer: menus, HUDs, zoom, shaders, sounds, tooltips.

A name only makes a mod a candidate: server_instance.find_client_only_mods keeps it when the file adds items, another mod
needs it, players could not join without it, or Modrinth says this very file runs on a server.
Researched 2026-12-31 from the exclude lists of itzg/docker-minecraft-server and ServerPackCreator; each name was then
looked up on Modrinth, and mods with a server side (AppleSkin, Ping Wheel, CTM, LazyDFU...) were left out on purpose.
"""
import re

CLIENT_MOD_NAMES = frozenset("""
    3dskinlayers absolutelynotazoommod acceleratedrendering adaptivetooltips advancedchat advancedchatcore
    advancedchathud advancedcompas advancementplaques advancementscreenshot ae2emicrafting ambientenvironment
    ambientsounds amecs animationoverhaul antighost anviltooltipmod areyoublind armorchroma armorhud
    armorsoundtweak armortoughnessbar audioextensionforfancymenu audioimprovements autojoin autoreconnect autoswap
    auudio axolotlbuckets backtools badoptimizations battyscoordinatesplusmod beehivetooltips beenfo
    betteradvancements betteranimationscollection betterbiomeblend betterclouds betterdarkmode betterf3 betterfog
    betterfoliage betterfps bettergrassify betterhp bettermodlist bettermodsbutton betterpingdisplay
    betterplacement betterrecipebook bettertab bettertaskbar betterthanbunnies betterthirdperson bettertipsnbttag
    bettertitlescreen bettertooltips bhmenu biomeinfo biomemusic blockdropsjeiaddon blur boatitemview bobby
    bocchium bocchud borderless borderlesswindow bruteforcerenderingculling catalogue catjam cavedust charmonium
    chatanimation chatheads chatnotify chattoggle cherishedworlds chloride chunkanimator citresewn cleanview
    clearwater clickableadvancements clickadv clientcrafting clienttweaks cobblemonemicompat cobblemoniwa
    cobblemonmoveinspector cobblemonuitweaks colorfullighting colorwheel colorwheelpatcher combatmusic
    compasscoords completionistsindex configmenus continuity controllable controlling craftpresence crashassistant
    createbetterfps cubium culllessleaves customcrosshairmod customcursor customcursormod customdiscordrpc
    custommainmenu cutthrough cwb dahud darkmodeeverywhere dashloader deathlogplus defaultoptions defaultsettings
    deleteworldstotrash detailarmorbar ding disablecustomworldsadvice discordrpc distractionfreerecipes
    drippyloadingscreen dripsounds dropconfirm durability101 durabilitynotifier durabilitytooltip dynamiccrosshair
    dynamicfps dynamiclights dynamiclightsreforged dynamicmusic dynamicsurroundingshuds dynamicview easiervillagertrading
    eatinganimation effectinsights effective effectsleft embeddium embeddiumextension embeddiumextras emiffect
    emitrade emitrades enhancedbossbars enhancedtooltips entitycollisionfpsfix entityculling entitymodelfeatures
    entitytexturefeatures equipmentcompare euphoriapatcher euphoriapatches extremesoundmuffler ezzoom
    fabriccustomcursormod fadingnightvision fallingleaves fancyblockparticles fancymenuvideoextension
    fancyvideoapi farsight fasterladderclimbing fastipping fastquit feytweaks firstperson firstpersonmod flerovium
    flickerfix floppyhud fmaudioextension fogtweaker forgecustomcursormod forgematica forgeshot forgeskyboxes
    fpsmonitor fpsreducer fpsreducer2 freecam freelook fullbrightnesstoggle fullscreenwindowed
    fullscreenwindowedborderlessforminecraft gamemenumodoption gnetum gpumemleakfix gputape guiclock guicompass
    guifollowers healthoverlay helditemtooltips hennyfullbright hidehands hidehud hidekeybinding hidenameplates
    highlighter idleboost imblocker immediatelyfast immediatelyfastreforged immersivedamageindicators indium
    inlinetooltips inmisaddon inventoryhud inventoryprofilesnext iris irisflywheel irisflywheelcompat irisshaders
    itemborders itemhighlighter itemlocks itemphysiclite itemstitchingfix itemzoom jecharacters jehc
    jeihoversearch jeioptimizer jeitrimhider justenoughdrags justenoughmekanismmultiblocks justenoughresourcesjer
    justzoom keeptheresourcepack keybindbundles keybindspurger keymap keywizard languagereload lazylanguageloader
    leavemybarsalone legendarytooltips lightoverlay lighty litematica lloverlayreloaded loadmyresources
    lockminecartview longerchathistory lootbeams lootcapacitortooltips lootjournal macosinputfixes magnesiumextras
    makebubblespop maptooltip mcqoy mekalus memoryusagescreen menufpsunlocker menumobs mindfuldarkness
    minecraftcapes minecraftrichpresence minihud miningspeedtooltips missingmodschecker mobends modcredits
    modelgapfix modnametooltip morecobblemontweaks moreoverlays mousetweaks mousewheelie movementvision
    musicdelayreducer musicdurationreducer neat nekosenchantedbooks neoculus nicerskies noautojump nofog nolijium
    nonvflash nopackcompatcheck norecipebook nosearchbar notenoughanimations notifmod oculus okzoomer optigui
    overflowingbars overlaytweaks overloadedarmorbar packmenu packmodemenu panorama paperdoll particleeffects
    particlerain particular particull perdimensionbrightness physicsmod pinghud playerlistheads presencefootsteps
    reauth rebindnarrator reblured redstonesoundslider reesessodiumoptions reforgium relictium renderscale
    resourcepackorganizer resourcepackoverrides resourcereloader rpghud rrls rubidium rubidiumextra rubidiumextras
    ryoamiclights screenshottoclipboard screenshotviewer seamlessloadingscreen searchables shouldersurfing
    shulkerboxviewer shulkertooltip shutupexperimentalsettings shutupglerror simplediscordrichpresence simplefog
    simplerpc simplezoom skinlayers3d smarthud smartparticles smithingtemplateviewer smokesuppression
    smoothcameramovement smoothfont smoothswapping sodium sodiumcoreshadersupport sodiumdynamiclights sodiumextra
    sodiumextras sodiumleafculling sodiumoptionsapi sodiumoptionsmodcompat sodiumrubidiumocclusioncullingfix
    sodiumshadersupport sortedenchantments soundfilters soundreloader statuseffectbars statuseffectbarsreforged
    stellarsky stylisheffects subtleguitweaks swingthroughgrass talkingheads textruesembeddiumoptions
    textruesrubidiumoptions threatengl timestampchat tipthescales toastcontrol tooltipfix tooltipscroller
    torohealth torohealthdamageindicators totaldarkness toughnessbar translucentwindow travelerstitles
    truedarkness tweakeroo twitchchat ungrabmousemod vanillazoom vanillin visuality voidfog voxelmap vrcombat
    wakes weatherrefind welcomescreen whatsthatslot wheredididie windowedfullscreen windy xaeroplus
    xanderssodiumoptions yeetusexperimentus yisthereautojump youmustknowthisnotice yungsmenutweaks zoomify zume
""".split())

# The name ends where the version, the loader or the end begins: "sound" must not match "sound-physics".
_NAME_END = re.compile(r"[-_ .+\[\]()]*(?:(?:neo)?forge|fabric|quilt|universal|client|mc|v?\d|jar$)", re.I)


def is_listed_client_mod(filename: str) -> bool:
    """"MouseTweaks-2.10-mc1.12.2.jar" and "mouse_tweaks-forge-1.0.jar" are both "mousetweaks"."""
    text = re.sub(r"^\[[^\]]*\]", "", filename.replace("%20", " "))
    name = ""
    for i, ch in enumerate(text):
        if ch.isalnum():
            name += ch.lower()
            if name in CLIENT_MOD_NAMES and _NAME_END.match(text, i + 1):
                return True
    return False
